/* Parameters stay in this page; API keys are loaded from the signed-in user's account. */
(() => {
  function init() {
    const sidebar = document.querySelector('.docs-guide-sidebar');
    if (!sidebar || sidebar.querySelector('.docs-builder')) return;
    const placeholderKey = 'sk-REPLACE_WITH_YOUR_API_KEY';
    const apiBase = './api/v1';
    const builders = [];
    let keys = [];
    let groups = [];
    let publicModels;
    let publicModelDetails = {};
    let catalogRequest;
    let selectedKeyId = '';
    let claudeProfile = null;
    let claudeProfileKey;
    let claudeProfileRequest;
    let keyState = 'loading';
    let loadedToken = null;
    let keyRequest = null;
    let requestVersion = 0;
    const fields = {};
    let refresh;

    const bashString = value => "'" + value.replace(/'/g, "'\"'\"'") + "'";
    const powershellString = value => "'" + value.replace(/'/g, "''") + "'";
    const jsonString = value => JSON.stringify(value);
    const hasEffort = model => /^(claude-|gpt-6|gpt-5\.6|kimi-k3|deepseek-v4\.1-flash|nemotron-)/i.test(model);
    function authToken() {
      try { return localStorage.getItem('auth_token'); } catch { return null; }
    }
    function usableKey(key) {
      return key.status === 'active' && (!key.expires_at || Date.parse(key.expires_at) > Date.now())
        && (!key.quota || key.quota_used < key.quota) && typeof key.key === 'string'
        && /^[\x21-\x7e]+$/.test(key.key) && key.key !== placeholderKey;
    }

    function fallbackClaudeProfile() {
      const models = [...document.querySelectorAll('[data-model-kind="chat"]')].filter(button => button.dataset.excluded !== 'true');
      const windows = models.map(button => Number(button.dataset.claudeContextWindow) || 0);
      const maximum = Math.max(0, ...windows);
      const modelSettings = {};
      for (const [index, button] of models.entries()) {
        if (windows[index] >= 100000 && !/^claude-/i.test(button.dataset.modelId)) {
          modelSettings['sub2api-anthropic-' + button.dataset.modelId] = { autoCompactWindow: windows[index] };
        }
      }
      return {max_context_tokens: maximum, model_settings: modelSettings,
        has_unknown_window: windows.includes(0), requires_per_model_compaction: windows.some(window => window !== maximum)};
    }

    function applyClaudeProfile(config, extension) {
      const profile = claudeProfile || fallbackClaudeProfile();
      const environment = extension
        ? Object.fromEntries(config['claudeCode.environmentVariables'].map(entry => [entry.name, entry.value])) : config.env;
      environment.CLAUDE_CODE_MAX_CONTEXT_TOKENS = String(profile.max_context_tokens || '');
      environment.CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT =
        profile.has_unknown_window || !profile.max_context_tokens || (extension && profile.requires_per_model_compaction) ? '1' : '0';
      environment.CLAUDE_CODE_DISABLE_1M_CONTEXT = '0';
      if (extension) {
        config['claudeCode.environmentVariables'] = Object.entries(environment).map(([name, value]) => ({name, value}));
      } else {
        config.modelSettings = profile.model_settings;
      }
      return JSON.stringify(config, null, 2);
    }

    async function refreshClaudeProfile() {
      const key = keys.find(item => String(item.id) === selectedKeyId && usableKey(item))?.key;
      if (key === claudeProfileKey) return;
      claudeProfileKey = key;
      claudeProfile = null;
      claudeProfileRequest?.abort();
      if (!key) return;
      const controller = new AbortController();
      claudeProfileRequest = controller;
      const timeout = setTimeout(() => controller.abort(), 5000);
      try {
        const response = await fetch('./v1/models', {
          headers: { Authorization: 'Bearer ' + key, 'X-Sub2API-Model-Catalog': 'claude-code' },
          signal: controller.signal, redirect: 'error', cache: 'no-store'
        });
        if (!response.ok) return;
        const profile = (await response.json()).sub2api_client_profile;
        if (controller.signal.aborted || key !== claudeProfileKey || !profile?.model_settings ||
            typeof profile.has_unknown_window !== 'boolean' || typeof profile.requires_per_model_compaction !== 'boolean' ||
            (profile.max_context_tokens !== undefined && (!Number.isSafeInteger(profile.max_context_tokens) || profile.max_context_tokens <= 0))) return;
        const modelSettings = Object.fromEntries(Object.entries(profile.model_settings).filter(([alias, settings]) =>
          alias.startsWith('sub2api-anthropic-') && Number.isSafeInteger(settings?.autoCompactWindow) && settings.autoCompactWindow >= 100000));
        claudeProfile = {...profile, model_settings: modelSettings};
        renderAll();
      } catch {
        // Configuration remains available from the bundled model catalog.
      } finally {
        clearTimeout(timeout);
        if (claudeProfileRequest === controller) claudeProfileRequest = null;
      }
    }

    const toolPrompts = new Map([['image_generation','画一只坐在窗边的橘猫'],['image_recognition','描述图片并读出文字']]);
    let previousTool = 'image_generation';
    const realtimeUrl = document.getElementById('realtime-url');
    const realtimeModels = [...document.querySelectorAll('[data-realtime-model]')];
    const defaultRealtimeUrl = realtimeUrl?.textContent.trim();
    const isRealtimeHash = () => ['#realtime', '#realtime-prices'].includes(location.hash);

    function renderToolCode(builder) {
      const tool = fields.tool.value;
      if (tool !== previousTool) {
        if (toolPrompts.has(previousTool)) toolPrompts.set(previousTool, fields.imagePrompt.value);
        if (toolPrompts.has(tool)) fields.imagePrompt.value = toolPrompts.get(tool);
        previousTool = tool;
      }
      const prompt = fields.imagePrompt.value;
      const image = fields.toolImage.value.trim() || 'image.png';
      const query = fields.searchWords.value;
      const taskId = fields.imageTask.value.trim() || 'imgtask_替换为返回的任务编号';
      const imageSize = fields.imageSize.value;
      const key = keys.find(item => String(item.id) === selectedKeyId && usableKey(item))?.key || placeholderKey;
      const base = 'https://aerisun.top/sub2api/v1/tools/';
      function curl(name, body, idempotent = false) {
        return 'curl -sS ' + base + name + ' \\\n  -H "Authorization: Bearer $SUB2API_API_KEY" \\\n  -H \'Content-Type: application/json\' \\\n' + (idempotent ? '  -H "Idempotency-Key: image-$(date +%s)-$$" \\\n' : '') + '  -d ' + bashString(JSON.stringify(body));
      }
      function powershell(name, assignments, idempotent = false, prelude = '') {
        return prelude + '$body = @{\n' + assignments.map(([name, value]) => '  ' + name + ' = ' + value).join('\n')
          + '\n} | ConvertTo-Json -Depth 6\nInvoke-RestMethod -Method Post -Uri ' + powershellString(base + name)
          + ' `\n  -Headers @{ Authorization = "Bearer $env:SUB2API_API_KEY"' + (idempotent ? '; "Idempotency-Key" = [guid]::NewGuid().ToString()' : '')
          + ' } `\n  -ContentType \'application/json; charset=utf-8\' `\n  -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) | ConvertTo-Json -Depth 20';
      }
      const gen = { model: fields.imageModel.value, prompt, size:'1024x1024', imageSize, n:1 };
      const poll = { task_id:taskId, wait_seconds:30 };
      const remote = /^https?:\/\//i.test(image) || image.startsWith('data:');
      let recognizeLinux = curl('image_recognition', { image, prompt });
      let recognizeWindows = powershell('image_recognition', [['image',powershellString(image)],['prompt',powershellString(prompt)]]);
      if (!remote) {
        recognizeLinux = 'curl -sS ' + base + 'image_recognition \\\n  -H "Authorization: Bearer $SUB2API_API_KEY" \\\n  -F ' + bashString('image=@' + image) + ' \\\n  --form-string ' + bashString('prompt=' + prompt);
        recognizeWindows = 'curl.exe -sS ' + base + 'image_recognition `\n  -H "Authorization: Bearer $env:SUB2API_API_KEY" `\n  -F ' + powershellString('image=@' + image) + ' `\n  --form-string ' + powershellString('prompt=' + prompt);
      }
      const outputs = {
        'tools-key-code': 'export SUB2API_API_KEY=' + bashString(key),
        'tools-key-windows-code': '$env:SUB2API_API_KEY = ' + powershellString(key),
        'image-generation-code': curl('image_generation', gen, true),
        'image-generation-windows-code': powershell('image_generation', [['model',powershellString(fields.imageModel.value)],['prompt',powershellString(prompt)],['size',"'1024x1024'"],['imageSize',powershellString(imageSize)],['n','1']], true),
        'image-poll-code': curl('image_generation', poll),
        'image-poll-windows-code': powershell('image_generation', [['task_id',powershellString(taskId)],['wait_seconds','30']]),
        'vision-code': recognizeLinux,
        'vision-windows-code': recognizeWindows,
        'tools-search-code': curl('web_search', { query, max_results:20 }),
        'tools-search-windows-code': powershell('web_search', [['query',powershellString(query)],['max_results','20']]),
      };
      if (tool === 'realtime' && defaultRealtimeUrl) {
        const url = new URL(defaultRealtimeUrl);
        url.searchParams.set('model', fields.realtimeModel.value);
        realtimeUrl.textContent = url.href;
        for (const label of realtimeModels) {
          const row = label.closest('tr');
          if (label.textContent === fields.realtimeModel.value) row.setAttribute('aria-current', 'true');
          else row.removeAttribute('aria-current');
        }
        const example = builder.templates.find(([code]) => code.id === 'realtime-python-code');
        if (example) outputs['realtime-python-code'] = example[1].replace(defaultRealtimeUrl, url.href);
      }
      for (const [code] of builder.templates) {
        code.textContent = outputs[code.id] ?? code.textContent;
        code.dataset.requiresKey = String(code.textContent.includes(placeholderKey));
        code.dataset.keyReady = String(key !== placeholderKey);
      }
      for (const panel of builder.section.querySelectorAll('[data-tool-panel]')) panel.hidden = panel.dataset.toolPanel !== tool;
    }

    function renderCode(builder) {
      const { section, templates } = builder;
      if (section.id === 'vision') { renderToolCode(builder); return; }
      const model = section.id === 'embedding' ? fields.embeddingModel.value || 'YOUR_EMBEDDING_MODEL_ID'
        : (fields.model.value === 'custom' ? fields.customModel.value.trim() : fields.model.value) || 'YOUR_MODEL_ID';
      const content = fields.content?.value ?? '';
      const imagePath = fields.image?.value.trim() || 'image.png';
      const selectedKey = keys.find(item => String(item.id) === selectedKeyId && usableKey(item));
      const key = selectedKey?.key || placeholderKey;
      const selectedEffort = hasEffort(model) ? fields.effort?.value : '';
      const effort = model.startsWith('gpt-6') || model.startsWith('gpt-5.6')
        ? (selectedEffort && selectedEffort !== 'auto' ? selectedEffort : 'medium') : selectedEffort;
      const texts = content.split(/\r?\n/).filter(line => line.trim());
      for (const [code, template] of templates) {
        const windows = code.closest('[data-command-panel]')?.dataset.commandPanel === 'windows';
        const quote = windows ? powershellString : bashString;
        let result = template.replace(/'(?:你的本站密钥|sk-REPLACE_WITH_YOUR_API_KEY)'/g, () => quote(key))
          .replace(/"((?:Bearer )?)(?:你的本站密钥|sk-REPLACE_WITH_YOUR_API_KEY)"/g,
            (_, prefix) => jsonString(prefix + key));
        if (section.id === 'direct') {
          if (windows) {
            result = result.replace(/model = '[^']*'/, () => 'model = ' + quote(model))
              .replace(/content = '[^']*'/, () => 'content = ' + quote(content));
          } else {
            const body = JSON.stringify({ model, ...(effort ? {reasoning_effort: effort} : {}),
              messages: [{role: 'user', content}] }, null, 2);
            result = result.replace(/-d '[\s\S]*'$/, () => '-d ' + quote(body));
          }
        } else if (section.id === 'embedding') {
          if (code.id.startsWith('rerank-')) {
            const rerank = fields.rerankModel.value || 'YOUR_RERANK_MODEL_ID';
            if (windows) {
              result = result.replace(/model = '[^']*'/, () => 'model = ' + quote(rerank))
                .replace(/query = '[^']*'/, () => 'query = ' + quote(content));
            } else {
              const body = JSON.parse(template.match(/-d '([\s\S]*)'$/)[1]);
              body.model = rerank;
              body.query = content;
              result = result.replace(/-d '[\s\S]*'$/, () => '-d ' + quote(JSON.stringify(body, null, 2)));
            }
          } else if (code.id === 'embedding-code') {
            const body = JSON.stringify({ model, input: texts, encoding_format: 'float' });
            result = result.replace(/-d '[\s\S]*'$/, () => '-d ' + quote(body));
          } else if (windows) {
            result = result.replace(/model = '[^']*'/, () => 'model = ' + quote(model))
              .replace(/input = @\([^\n]*\)/, () => 'input = @(' + texts.map(quote).join(', ') + ')');
          } else if (code.id === 'embedding-python-code') {
            result = result.replace(/"model": "[^"]+"/, () => '"model": ' + jsonString(model))
              .replace(/(ranking = post\("rerank", \{\s*"model": )"[^"]+"/,
                (_, prefix) => prefix + jsonString(fields.rerankModel.value || 'YOUR_RERANK_MODEL_ID'))
              .replace(/"input": \[[^\n]*\]/, () => '"input": [' + texts.map(jsonString).join(', ') + ']')
              .replace(/"query": "[^"\n]*"/, () => '"query": ' + jsonString(content));
          } else {
            result = result.replace(/model="[^"]*"/, () => 'model=' + jsonString(model))
              .replace(/input=\[[^\n]*\]/, () => 'input=[' + texts.map(jsonString).join(', ') + ']')
              .replace('api_key=os.environ["SUB2API_API_KEY"]', () => 'api_key=' + jsonString(key));
          }
        } else if (section.id === 'python') {
          result = result.replace(/model="[^"]*"/, () => 'model=' + jsonString(model))
            .replace(/image_path = Path\("[^"]*"\)/, () => 'image_path = Path(' + jsonString(imagePath) + ')');
          result = result.replace(/"(content|text)": "[^"\n]*"/g, (_, name) => jsonString(name) + ': ' + jsonString(content));
          result = result.replace('api_key=os.environ["SUB2API_API_KEY"]', () => 'api_key=' + jsonString(key));
        } else if (section.id === 'claude' || section.id === 'vscode') {
          result = applyClaudeProfile(JSON.parse(result), section.id === 'vscode');
        }
        if (effort && section.id === 'direct' && windows) {
          result = result.replace(/(model = '[^']*')/, '$1\n  reasoning_effort = ' + quote(effort));
        }
        if (effort && section.id === 'python') {
          result = result.replace(/(model="[^"]*",)/, '$1\n    reasoning_effort=' + jsonString(effort) + ',');
        }
        code.textContent = result;
        code.dataset.requiresKey = String(result.includes(placeholderKey) || result.includes('你的本站密钥'));
        code.dataset.keyReady = String(key !== placeholderKey);
      }
    }

    function updateKeys() {
      const usable = keys.filter(usableKey);
      if (!usable.some(key => String(key.id) === selectedKeyId)) selectedKeyId = '';
      if (!selectedKeyId && usable.length === 1) selectedKeyId = String(usable[0].id);
      const labels = {
        loading: '正在加载你的密钥…', login: '登录后可选择已有密钥',
        expired: '登录已过期，请重新登录', error: '密钥加载失败，请重试',
        ready: usable.length ? '选择你的密钥' : '暂无可用密钥',
      };
      const select = fields.key;
      select.replaceChildren(new Option(labels[keyState], ''));
      for (const key of keys) {
        const status = usableKey(key) ? '' : ' · 不可用';
        const masked = key.key ? key.key.slice(0, 6) + '…' + key.key.slice(-4) : '';
        const option = new Option((key.name || '未命名密钥') + ' · ' + masked + status, String(key.id));
        option.disabled = !usableKey(key);
        select.append(option);
      }
      select.value = selectedKeyId;
      select.disabled = keyState !== 'ready' || !usable.length;
      refresh.disabled = keyState === 'loading';
      updateCatalog();
      refreshClaudeProfile();
      renderAll();
    }

    // The bundled catalog, examples and search work immediately, even offline.
    // User permissions and public metadata are refreshed independently of the selected key's discovery profile.
    async function loadCatalog(token, version) {
      catalogRequest?.abort();
      const controller = new AbortController();
      catalogRequest = controller;
      const timeout = setTimeout(() => controller.abort(), 5000);
      try {
        const response = await fetch(apiBase + (token ? '/groups/available' : '/model-plaza'), {
          headers: token ? { Authorization: 'Bearer ' + token } : {},
          signal: controller.signal, credentials: 'same-origin', cache: 'no-store',
        });
        if (!response.ok) return;
        const payload = await response.json();
        if (payload.code !== 0 || version !== requestVersion || authToken() !== token) return;
        if (token) {
          if (!Array.isArray(payload.data)) return;
          groups = payload.data;
        } else {
          if (!Array.isArray(payload.data?.groups)) return;
          const models = payload.data.groups.find(group => group.id === 9)?.models ?? [];
          publicModels = [...new Set(models.flatMap(item => [item.name,
            ...(item.tool_models ?? []).map(option => option.name)]))];
          publicModelDetails = Object.fromEntries(models.filter(item => item.kind)
            .map(item => [item.name.toLowerCase(), item]));
        }
        if (updateCatalog()) renderAll();
      } catch {
        // An unavailable catalog must not interrupt the independent key picker.
      } finally {
        clearTimeout(timeout);
        if (catalogRequest === controller) catalogRequest = null;
      }
    }

    async function loadKeys() {
      const version = ++requestVersion;
      keyRequest?.abort();
      keyRequest = null;
      const token = authToken();
      const previousSelection = token === loadedToken ? selectedKeyId : '';
      if (token !== loadedToken) groups = [];
      loadedToken = token;
      keys = [];
      selectedKeyId = '';
      keyState = token ? 'loading' : 'login';
      updateKeys();
      loadCatalog(token, version);
      if (!token) return;
      const controller = new AbortController();
      keyRequest = controller;
      const timeout = setTimeout(() => controller.abort(), 7000);
      try {
        const items = [];
        for (let page = 1; ; page++) {
          const response = await fetch(apiBase + '/keys?page=' + page + '&page_size=100', {
            headers: { Authorization: 'Bearer ' + token }, credentials: 'same-origin', signal: controller.signal,
          });
          if (version !== requestVersion) return;
          if (token !== authToken()) { loadKeys(); return; }
          if (response.status === 401) {
            if (version !== requestVersion) return;
            keyState = 'expired';
            return;
          }
          if (!response.ok) throw new Error('keys');
          const payload = await response.json();
          if (payload.code !== 0 || !Array.isArray(payload.data?.items) || !Number.isFinite(payload.data.total)) throw new Error('keys');
          items.push(...payload.data.items);
          if (!payload.data.items.length || items.length >= payload.data.total) break;
        }
        if (version !== requestVersion) return;
        if (token !== authToken()) { loadKeys(); return; }
        keys = items;
        selectedKeyId = previousSelection;
        keyState = 'ready';
      } catch {
        if (version !== requestVersion) return;
        keyState = 'error';
      } finally {
        clearTimeout(timeout);
        if (version === requestVersion) {
          keyRequest = null;
          updateKeys();
        }
      }
    }

    const catalog = [...document.querySelectorAll('[data-model-id]')];
    const published = new Set(catalog.map(button => button.dataset.modelId.toLowerCase()));
    const toolIds = new Set(['image_generation', 'image_recognition', 'web_search']);
    const search = document.getElementById('models-search');
    function filterCatalog() {
      const term = search.value.trim().toLowerCase();
      let matches = 0;
      for (const group of document.querySelectorAll('.docs-model-group')) {
        const family = group.querySelector('h3').textContent.toLowerCase();
        let visible = 0;
        for (const button of group.querySelectorAll('[data-model-id]')) {
          const { modelId, modelKind, excluded } = button.dataset;
          const keywords = family === 'openai' ? 'openai codex' : family;
          button.hidden = excluded === 'true' || !(keywords + ' ' + modelKind + ' ' + modelId.toLowerCase() +
            ' ' + button.textContent.toLowerCase()).includes(term);
          if (!button.hidden) visible++;
        }
        group.hidden = !visible;
        matches += visible;
      }
      document.getElementById('models-count').textContent = matches + ' 个模型';
      document.getElementById('models-empty').hidden = matches !== 0;
    }
    search.addEventListener('input', filterCatalog);

    const matchesModel = (model, names) => names.some(name => {
      const id = model.toLowerCase();
      const pattern = name.toLowerCase();
      return pattern.endsWith('*') ? id.startsWith(pattern.slice(0, -1)) : id === pattern;
    });
    let catalogSignature;
    function addNewModels(ids, details) {
      // Only exact, published model IDs belong in examples.
      const added = new Set();
      const extras = document.createElement('div');
      extras.className = 'docs-model-group';
      extras.innerHTML = '<h3>其他模型</h3><div class="docs-model-ids"></div>';
      for (const id of ids) {
        const name = id.toLowerCase();
        if (published.has(name) || toolIds.has(name) || added.has(name) ||
            !/^[a-z0-9][a-z0-9._:/-]{0,199}$/.test(name)) continue;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'docs-model-id docs-copy btn btn-secondary';
        button.dataset.modelId = button.dataset.copy = button.textContent = id;
        button.dataset.modelKind = details[name]?.kind || (name.startsWith('gpt-realtime-') ? 'realtime'
          : name.startsWith('gpt-image-') ? 'image' : name.includes('-rerank-') ? 'rerank'
          : /embedding|-embed-/.test(name) ? 'embedding' : 'chat');
        button.setAttribute('aria-label', '复制 ' + id);
        extras.lastElementChild.append(button);
        added.add(name);
      }
      if (added.size) {
        extras.dataset.additional = 'true';
        document.querySelector('.docs-model-catalog').append(extras);
      }
    }

    function updateCapabilityOptions() {
      for (const [field, kind] of [['embeddingModel', 'embedding'], ['rerankModel', 'rerank'], ['imageModel', 'image']]) {
        const select = fields[field];
        if (!select) continue;
        const previous = select.value;
        select.replaceChildren();
        for (const button of document.querySelectorAll('[data-model-id][data-model-kind="' + kind + '"]')) {
          if (button.dataset.excluded !== 'true') {
            select.append(new Option(button.textContent, button.dataset.modelId));
          }
        }
        if (!select.options.length) select.append(new Option('当前密钥无可用模型', ''));
        select.disabled = !select.options[0].value;
        if ([...select.options].some(option => option.value === previous)) select.value = previous;
      }
    }

    function updateCatalog() {
      const selected = keys.find(item => String(item.id) === selectedKeyId && usableKey(item));
      const access = selected ? groups.filter(group => group.id === selected.group_id) : groups;
      const restricted = access.length > 0 && access.every(group => group.model_allowlist?.enabled);
      const permitted = restricted ? access.flatMap(group => group.model_allowlist.models) : publicModels;
      const allowed = selected?.allowed_models;
      const details = Object.assign({}, publicModelDetails, ...access.map(group => group.model_allowlist?.model_details || {}));
      const scope = document.getElementById('models-scope');
      scope.textContent = restricted || allowed?.length
        ? (selected ? '当前密钥的模型目录。' : '当前账号的模型目录。')
        : '公开模型目录，实际可用范围以密钥权限为准。';
      const signature = JSON.stringify([permitted, allowed, details]);
      if (signature === catalogSignature) return false;
      catalogSignature = signature;
      document.querySelector('.docs-model-group[data-additional]')?.remove();
      if (permitted) addNewModels(permitted, details);
      const previous = fields.model.value;
      fields.model.replaceChildren();
      for (const group of document.querySelectorAll('.docs-model-group')) {
        const options = document.createElement('optgroup');
        options.label = group.querySelector('h3').textContent;
        for (const button of group.querySelectorAll('[data-model-id]')) {
          const detail = details[button.dataset.modelId.toLowerCase()];
          if (detail?.kind) button.dataset.modelKind = detail.kind;
          button.textContent = detail?.display_name || button.dataset.modelLabel || button.dataset.modelId;
          const { modelId, modelKind } = button.dataset;
          const included = !permitted || matchesModel(modelId, permitted);
          const keyAllows = !allowed?.length || matchesModel(modelId, allowed)
            || (modelKind === 'image' && allowed.includes('image_generation'));
          button.dataset.excluded = String(!included || !keyAllows);
          if (included && keyAllows && modelKind === 'chat') options.append(new Option(modelId, modelId));
        }
        if (options.children.length) fields.model.append(options);
      }
      fields.model.append(new Option('自定义模型 ID…', 'custom'));
      const preferred = previous || 'gpt-6-sol';
      if ([...fields.model.options].some(option => option.value === preferred)) fields.model.value = preferred;
      fields.customModel.hidden = fields.model.value !== 'custom';
      updateCapabilityOptions();
      filterCatalog();
      return true;
    }

    for (const section of document.querySelectorAll('[data-guide-builder]')) {
      builders.push({ section,
        templates: [...section.querySelectorAll('pre code[id]:not([data-static-example])')].map(code => [code, code.textContent]),
      });
    }
    const form = document.createElement('form');
    form.className = 'docs-builder';
    form.id = 'guide-settings';
    form.setAttribute('aria-label', '全局配置');
    form.innerHTML = '<div class="docs-builder-fields"></div>';
    const grid = form.firstElementChild;
    function field(name, label, tag) {
      const wrapper = document.createElement('div');
      wrapper.className = 'docs-builder-field';
      const caption = document.createElement('label');
      const control = document.createElement(tag);
      control.id = 'guide-' + name;
      control.name = name;
      control.className = 'input';
      caption.htmlFor = control.id;
      caption.textContent = label;
      wrapper.append(caption, control);
      grid.append(wrapper);
      fields[name] = control;
      return wrapper;
    }
    const modelField = field('model', '模型', 'select');
    const customModel = document.createElement('input');
    customModel.className = 'input docs-builder-custom-model';
    customModel.id = 'guide-custom-model';
    customModel.setAttribute('aria-label', '自定义模型 ID');
    customModel.placeholder = '输入模型 ID';
    customModel.autocomplete = 'off';
    customModel.spellcheck = false;
    customModel.hidden = true;
    fields.customModel = customModel;
    modelField.append(customModel);
    updateCatalog();
    const effortField = field('effort', '思考强度', 'select');
    for (const [value, label] of [['low', '低'], ['medium', '中'], ['high', '高'], ['xhigh', '超高'], ['max', '最大']]) {
      fields.effort.append(new Option(label, value));
    }
    fields.effort.value = fields.model.value.startsWith('gpt-') && !fields.model.value.startsWith('gpt-6.2-') ? 'medium' : 'low';
    effortField.hidden = !hasEffort(fields.model.value);
    const embeddingField = field('embeddingModel', '向量模型', 'select');
    embeddingField.hidden = true;
    const rerankField = field('rerankModel', '重排模型', 'select');
    rerankField.hidden = true;
    const toolField = field('tool', '工具', 'select');
    for (const [value,label] of [['image_generation','生图'],['image_recognition','识图'],['web_search','联网搜索']]) fields.tool.append(new Option(label,value));
    if (realtimeModels.length) fields.tool.append(new Option('实时语音', 'realtime'));
    toolField.hidden = true;
    const realtimeModelField = field('realtimeModel', '语音模型', 'select');
    for (const label of realtimeModels) fields.realtimeModel.append(new Option(label.textContent, label.textContent));
    realtimeModelField.hidden = true;
    const keyField = field('key', '选择你的密钥', 'select');
    const actions = document.createElement('div');
    actions.className = 'docs-builder-key-actions';
    const keyLink = document.createElement('a');
    keyLink.href = '/sub2api/keys';
    keyLink.target = '_top';
    keyLink.textContent = '创建密钥';
    refresh = document.createElement('button');
    refresh.type = 'button';
    refresh.textContent = '刷新';
    refresh.addEventListener('click', loadKeys);
    actions.append(keyLink, refresh);
    keyField.append(actions);
    const contentField = field('content', '内容', 'textarea');
    contentField.classList.add('docs-builder-wide');
    fields.content.rows = 3;
    fields.content.value = '你好';
    fields.content.placeholder = '输入内容';
    const imageField = field('image', '图片路径', 'input');
    imageField.classList.add('docs-builder-wide');
    fields.image.value = 'image.png';
    imageField.hidden = true;
    const imageModelField = field('imageModel', '图片模型', 'select');
    imageModelField.hidden = true;
    updateCapabilityOptions();
    if ([...fields.imageModel.options].some(option => option.value === 'gpt-image-2.5-flare')) {
      fields.imageModel.value = 'gpt-image-2.5-flare';
    }
    const imageSizeField = field('imageSize', '图片规格', 'select');
    for (const value of ['1K','2K','4K']) fields.imageSize.append(new Option(value,value));
    const imagePromptField = field('imagePrompt', '图片提示词', 'textarea');
    fields.imagePrompt.rows = 3;
    fields.imagePrompt.value = '画一只坐在窗边的橘猫';
    const toolImageField = field('toolImage', '图片地址或路径', 'input');
    fields.toolImage.value = 'image.png';
    const imageTaskField = field('imageTask', '生图任务编号', 'input');
    fields.imageTask.placeholder = 'imgtask_…';
    const searchWordsField = field('searchWords', '搜索词', 'textarea');
    fields.searchWords.rows = 3;
    fields.searchWords.value = '今天的科技新闻';
    const toolParams = [imageModelField, imageSizeField, imagePromptField, toolImageField, imageTaskField, searchWordsField];
    for (const el of toolParams) el.hidden = true;
    for (const el of toolParams.slice(2)) el.classList.add('docs-builder-wide');
    const toggleSettings = document.createElement('button');
    toggleSettings.type = 'button';
    toggleSettings.className = 'docs-settings-toggle';
    toggleSettings.setAttribute('aria-controls', form.id);
    toggleSettings.setAttribute('aria-expanded', 'false');
    toggleSettings.addEventListener('click', () => {
      toggleSettings.setAttribute('aria-expanded', String(toggleSettings.getAttribute('aria-expanded') !== 'true'));
    });
    sidebar.append(toggleSettings, form);
    const modelEfforts = new Map([[fields.model.value, fields.effort.value]]);
    let previousModel = fields.model.value;
    const renderAll = () => {
      const model = fields.model.value === 'custom' ? fields.customModel.value.trim() : fields.model.value;
      if (model !== previousModel) {
        modelEfforts.set(previousModel, fields.effort.value);
        const defaultEffort = model.startsWith('gpt-') && !model.startsWith('gpt-6.2-') ? 'medium' : 'low';
        fields.effort.value = modelEfforts.get(model) || defaultEffort;
        previousModel = model;
      }
      effortField.hidden = !hasEffort(model);
      builders.forEach(renderCode);
      updateActiveSection();
    };
    form.addEventListener('submit', event => event.preventDefault());
    function renderInput(event) {
      if (![fields.key, fields.model, fields.tool, fields.realtimeModel].includes(event.target)) renderAll();
    }
    form.addEventListener('input', renderInput);
    fields.tool.addEventListener('change', () => {
      if (isRealtimeHash() && fields.tool.value !== 'realtime') history.replaceState(null, '', '#vision');
      renderAll();
      if (toolsSection.getBoundingClientRect().top < 0) toolsSection.scrollIntoView();
    });
    fields.realtimeModel.addEventListener('change', renderAll);
    fields.model.addEventListener('change', () => {
      fields.customModel.hidden = fields.model.value !== 'custom';
      effortField.hidden = !hasEffort(fields.model.value);
      if (!fields.customModel.hidden) fields.customModel.focus();
      renderAll();
    });
    fields.key.addEventListener('change', () => {
      selectedKeyId = fields.key.value;
      updateKeys();
    });
    const sections = [...document.querySelectorAll('.docs-guide-section')];
    const links = [...sidebar.querySelectorAll('.docs-sidenav a')];
    const toolsSection = document.getElementById('vision');
    const mobileToolSwitch = toolsSection?.querySelector('.docs-mobile-tool-switch');
    const mobileTools = matchMedia('(max-width: 900px)');
    function placeToolSwitch() {
      if (mobileTools.matches && mobileToolSwitch) mobileToolSwitch.append(toolField, realtimeModelField, ...toolParams);
      else {
        grid.insertBefore(toolField, keyField);
        grid.insertBefore(realtimeModelField, keyField);
        grid.append(...toolParams);
      }
      updateActiveSection();
    }
    function updateActiveSection() {
      let active = sections[0];
      for (const section of sections) {
        if (section.getBoundingClientRect().top <= 100) active = section;
      }
      const toolsRect = toolsSection?.getBoundingClientRect();
      if ((location.hash === '#vision' || isRealtimeHash()) && toolsRect && toolsRect.top < innerHeight && toolsRect.bottom > 0) active = toolsSection;
      for (const link of links) {
        if (link.hash === '#' + active.id) link.setAttribute('aria-current', 'location');
        else link.removeAttribute('aria-current');
      }
      const toolsActive = active.id === 'vision';
      const toolControlsVisible = toolsActive || (mobileTools.matches && mobileToolSwitch);
      const tool = fields.tool.value;
      toolField.hidden = !toolControlsVisible;
      realtimeModelField.hidden = !toolControlsVisible || tool !== 'realtime';
      imageModelField.hidden = !toolControlsVisible || tool !== 'image_generation';
      imageSizeField.hidden = !toolControlsVisible || tool !== 'image_generation';
      imagePromptField.hidden = !toolControlsVisible || !toolPrompts.has(tool);
      toolImageField.hidden = !toolControlsVisible || tool !== 'image_recognition';
      imageTaskField.hidden = !toolControlsVisible || tool !== 'image_generation';
      searchWordsField.hidden = !toolControlsVisible || tool !== 'web_search';
      const clientSetup = active.dataset.guideBuilder === 'client';
      modelField.hidden = clientSetup || ['embedding', 'rerank', 'vision'].includes(active.id);
      contentField.hidden = clientSetup || active.id === 'rerank' || active.id === 'vision';
      const currentModel = fields.model.value === 'custom' ? fields.customModel.value.trim() : fields.model.value;
      toggleSettings.textContent = clientSetup ? '选择密钥' : '配置模型与密钥' + (currentModel ? ' · ' + currentModel : '');
      effortField.hidden = clientSetup || ['rerank', 'embedding', 'vision'].includes(active.id) || !hasEffort(currentModel);
      embeddingField.hidden = active.id !== 'embedding';
      rerankField.hidden = active.id !== 'embedding';
      imageField.hidden = true;
      contentField.querySelector('label').textContent = active.id === 'embedding' ? '文本（每行一条）' : '内容';
    }
    let scrollFrame;
    window.addEventListener('scroll', () => {
      if (scrollFrame) return;
      scrollFrame = requestAnimationFrame(() => { updateActiveSection(); scrollFrame = null; });
    }, { passive: true });
    function openToolFromHash() {
      if (!isRealtimeHash() || !realtimeModels.length) return;
      fields.tool.value = 'realtime';
      renderAll();
      document.getElementById(location.hash.slice(1))?.scrollIntoView();
      updateActiveSection();
    }
    mobileToolSwitch?.addEventListener('input', renderInput);
    mobileTools.addEventListener('change', placeToolSwitch);
    window.addEventListener('hashchange', () => {
      openToolFromHash();
      updateActiveSection();
    });
    placeToolSwitch();
    loadKeys();
    if (isRealtimeHash() && realtimeModels.length) openToolFromHash();
    window.addEventListener('storage', event => {
      if (event.key === 'auth_token' || event.key === 'auth_user' || event.key === null) loadKeys();
    });
    window.addEventListener('focus', () => {
      if (keyRequest) return;
      if (authToken() !== loadedToken) loadKeys();
      else if (!catalogRequest) loadCatalog(loadedToken, requestVersion);
    });
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && (authToken() !== loadedToken || keyState === 'error')) loadKeys();
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true });
  else init();
})();
