package repository

import (
	"context"
	"time"

	"github.com/Wei-Shaw/sub2api/internal/service"
	"github.com/lib/pq"
)

var _ service.MonitorCacheRepository = (*channelMonitorRepository)(nil)

// A worker that exits mid-check leaves a short lease. Keep the last completed
// observation visible during a refresh, except after a route change.
func (r *channelMonitorRepository) ClaimCacheCheck(ctx context.Context, id int64, client, route string) (bool, error) {
	result, err := r.db.ExecContext(ctx, `
 INSERT INTO channel_monitor_cache_checks AS c (monitor_id,client,route,next_check_at)
 VALUES ($1,$2,$3,now()+interval '5 minutes')
 ON CONFLICT (monitor_id,client) DO UPDATE SET
    route=excluded.route, next_check_at=excluded.next_check_at,
    checked_at=CASE WHEN c.route=excluded.route THEN c.checked_at END
 WHERE c.next_check_at<=now() OR c.route<>excluded.route`, id, client, route)
	if err != nil {
		return false, err
	}
	n, err := result.RowsAffected()
	return n == 1, err
}

func (r *channelMonitorRepository) SaveCacheCheck(ctx context.Context, id int64, client string, c service.MonitorCacheCheck, interval time.Duration) error {
	_, err := r.db.ExecContext(ctx, `
 UPDATE channel_monitor_cache_checks SET status=$4, read_tokens=$5, reason=$6, checked_at=now(),
 next_check_at=now()+CASE
   WHEN $4<>'hit' AND (checked_at IS NULL OR checked_at < now()-interval '1 hour')
     THEN interval '5 minutes'
   ELSE $7*interval '1 second'
 END
 WHERE monitor_id=$1 AND client=$2 AND route=$3`, id, client, c.Route, c.Status, c.ReadTokens, c.Reason, interval.Seconds())
	return err
}

func (r *channelMonitorRepository) ListCacheChecks(ctx context.Context, ids []int64, since time.Time) (map[int64]map[string]service.MonitorCacheCheck, error) {
	rows, err := r.db.QueryContext(ctx, `
 SELECT monitor_id,client,route,status,read_tokens,reason,checked_at FROM channel_monitor_cache_checks
 WHERE monitor_id=ANY($1) AND checked_at >= $2`, pq.Array(ids), since)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make(map[int64]map[string]service.MonitorCacheCheck)
	for rows.Next() {
		var id int64
		var client string
		var c service.MonitorCacheCheck
		if err := rows.Scan(&id, &client, &c.Route, &c.Status, &c.ReadTokens, &c.Reason, &c.CheckedAt); err != nil {
			return nil, err
		}
		if out[id] == nil {
			out[id] = make(map[string]service.MonitorCacheCheck)
		}
		out[id][client] = c
	}
	return out, rows.Err()
}
