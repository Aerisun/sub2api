package service

import (
	"context"
	"crypto/sha256"
	"fmt"
	"log/slog"
	"strings"
	"sync"
	"time"
)

const (
	monitorCacheInterval = 4 * time.Hour
	cacheClientCodex     = "codex"
	cacheClientCLI       = "claude_code"
	cacheClientVSCode    = "claude_vscode"
	cacheClientRetrieval = "retrieval"
)

type MonitorCacheCheck struct {
	Route      string    `json:"-"`
	Status     string    `json:"status"`
	ToolOK     *bool     `json:"tool_ok,omitempty"`
	ReadTokens int       `json:"read_tokens"`
	CheckedAt  time.Time `json:"checked_at"`
	Reason     string    `json:"reason,omitempty"`
}

type MonitorCacheRepository interface {
	ClaimCacheCheck(context.Context, int64, string, string) (bool, error)
	SaveCacheCheck(context.Context, int64, string, MonitorCacheCheck, time.Time) error
	ListCacheChecks(context.Context, []int64, time.Time) (map[int64]map[string]MonitorCacheCheck, error)
}

// Calculated on repository rows (encrypted key), never on a decrypted monitor.
// A renamed model, changed key or reassigned channel must start unverified.
func monitorCacheRoute(m *ChannelMonitor) string {
	fields := []string{m.Endpoint, m.Provider, m.APIMode, m.PrimaryModel, m.GroupName, m.APIKey, m.CheckMode}
	return fmt.Sprintf("%x", sha256.Sum256([]byte(strings.Join(fields, "\x00"))))
}

func currentCacheChecks(m *ChannelMonitor, checks map[string]MonitorCacheCheck) map[string]MonitorCacheCheck {
	if len(checks) == 0 {
		return nil
	}
	route := monitorCacheRoute(m)
	for client, c := range checks {
		if c.Route != route {
			delete(checks, client)
		}
	}
	return checks
}

func cacheProbeClients(m *ChannelMonitor, site string) []string {
	// Only our own dual-protocol endpoint can be probed with both client profiles.
	if !m.Enabled || m.APIKey == "" || defaultCheckMode(m.CheckMode) != MonitorCheckModeProbe ||
		!strings.HasPrefix(site, "https://") || strings.TrimRight(m.Endpoint, "/") != strings.TrimRight(site, "/") ||
		(m.Provider != MonitorProviderOpenAI && m.Provider != MonitorProviderAnthropic) {
		return nil
	}
	if isRetrievalMonitorMode(m.APIMode) {
		return []string{cacheClientRetrieval}
	}
	return []string{cacheClientCodex, cacheClientCLI, cacheClientVSCode}
}

// Tool and cache observations share one conversation per client, separate
// from the latency sample. Anchor the next check to the regular round so
// staggering clients does not gradually move their checks into another round.
func cacheProbeSchedule(m *ChannelMonitor, now time.Time) (time.Time, bool) {
	if m.LastCheckedAt != nil && now.Sub(*m.LastCheckedAt) < time.Minute {
		return time.Time{}, false
	}
	if time.Duration(m.IntervalSeconds)*time.Second == monitorCacheInterval {
		if m.LastCheckedAt == nil {
			return time.Time{}, false
		}
		next := m.LastCheckedAt.Add(monitorCacheInterval)
		// Wait for the new regular sample if a round is already overdue.
		return next, now.Before(next)
	}
	return now.Add(monitorCacheInterval), true
}

// The database lease prevents restarts and multiple replicas multiplying cost.
func (s *ChannelMonitorService) runCacheChecks(ctx context.Context, settings *SettingService) {
	repo, ok := s.repo.(MonitorCacheRepository)
	if !ok {
		return
	}
	timer := time.NewTimer(12 * time.Second)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-timer.C:
			if s.probeRuntime(ctx).ActiveProbesAllowed() {
				s.checkDueCaches(ctx, repo, settings.GetFrontendURL(ctx))
			}
			timer.Reset(70 * time.Second)
		}
	}
}

func (s *ChannelMonitorService) checkDueCaches(ctx context.Context, repo MonitorCacheRepository, site string) {
	monitors, err := s.repo.ListEnabled(ctx)
	if err != nil {
		slog.Warn("channel_monitor: list cache targets", "error", err)
		return
	}
	// Each conversation costs two requests. Run at most one client per model
	// per sweep to leave headroom on relays with a four-per-minute limit.
	var workers sync.WaitGroup
	slots := make(chan struct{}, 3)
	defer workers.Wait()
	for _, m := range monitors {
		clients := cacheProbeClients(m, site)
		next, due := cacheProbeSchedule(m, time.Now())
		if len(clients) == 0 || !due {
			continue
		}
		select {
		case <-ctx.Done():
			return
		case slots <- struct{}{}:
		}
		workers.Add(1)
		go func() {
			defer workers.Done()
			defer func() { <-slots }()
			route := monitorCacheRoute(m)
			for _, client := range clients {
				if ctx.Err() != nil || !s.probeRuntime(ctx).ActiveProbesAllowed() {
					return
				}
				claimed, err := repo.ClaimCacheCheck(ctx, m.ID, client, route)
				if err != nil {
					slog.Warn("channel_monitor: claim cache check", "monitor_id", m.ID, "error", err)
					continue
				}
				if !claimed {
					continue
				}
				current, err := s.repo.GetByID(ctx, m.ID)
				if err != nil || !current.Enabled || monitorCacheRoute(current) != route {
					return
				}
				s.decryptInPlace(current)
				check := MonitorCacheCheck{Status: "error", Reason: "credential"}
				if !current.APIKeyDecryptFailed && current.APIKey != "" {
					check = probeMonitorCache(ctx, current, client)
				}
				check.Route = route
				if err := repo.SaveCacheCheck(ctx, m.ID, client, check, next); err != nil {
					slog.Warn("channel_monitor: save cache check", "monitor_id", m.ID, "error", err)
				}
				return
			}
		}()
	}
}
