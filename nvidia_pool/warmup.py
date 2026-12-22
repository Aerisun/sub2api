"""Keep the selected NVIDIA origin connections warm without inference calls."""

import hashlib
import json

import httpx

from image_hub.proxy_qualifier import atomic_write


def keep_warm(stop, client, controller, route_file, targets, refresh_transport):
    previous = None
    with httpx.Client(base_url=controller, timeout=2, trust_env=False) as mihomo:
        while not stop.is_set():
            try:
                groups = mihomo.get('/group').raise_for_status().json()['proxies']
                by_name = {group['name']: group.get('now') for group in groups}
                selected = {name: by_name[name] for name in targets}
                if not all(isinstance(node, str) and node for node in selected.values()):
                    raise ValueError('Mihomo has no selected NVIDIA exit')
                provider = mihomo.get('/providers/proxies/aerisun-sg').raise_for_status().json()
                description = json.dumps([selected, provider['updatedAt']], sort_keys=True)
                generation = hashlib.sha256(description.encode()).hexdigest()
                if generation != previous:
                    route = {'generation': generation, 'selected': selected['NVIDIA-SG']}
                    atomic_write(route_file, json.dumps(route).encode())
                    refresh_transport()
                    previous = generation
            except (httpx.HTTPError, KeyError, TypeError, ValueError, OSError):
                pass  # Keep the current connections while the controller is unavailable.

            for url in targets.values():
                if stop.is_set():
                    return
                try:
                    client.head(url, timeout=4)
                except (httpx.HTTPError, OSError):
                    pass  # Normal inference owns the retry and rate-limit policy.
            stop.wait(25)
