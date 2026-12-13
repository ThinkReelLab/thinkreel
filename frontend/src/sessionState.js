/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

// 服务端 revision 决定元数据新旧；请求完成顺序不能决定名称和置顶状态。
// Server revision determines metadata freshness; request completion order cannot determine names
// or pinned states.
export class SessionState {
  metadata = new Map();
  snapshots = new Map();
  deleted = new Set();
  deleting = new Map();

  merge(session) {
    if (!session || this.deleted.has(session.id)) return null;
    const previous = this.metadata.get(session.id);
    const newest = previous && previous.revision > session.revision ? previous : session;
    this.metadata.set(session.id, newest);
    return newest;
  }

  list(sessions) {
    return sessions.map(session => this.merge(session)).filter(Boolean);
  }

  snapshot(data) {
    if (!data?.session) return data;
    const session = this.merge(data.session);
    if (!session) return null;
    const previous = this.snapshots.get(session.id);
    // 新会话关联不能拼接旧项目；延迟轮询/SSE 只更新属于当前项目的状态。
    // New session associations must not include old projects; delayed polling/SSE updates only the
    // current project's state.
    if (data.session.project_id !== session.project_id || (data.project?.id ?? null) !== (session.project_id ?? null)) {
      return previous?.session.project_id === session.project_id ? { ...previous, session }
        : { session, project: null, jobs: [], storyboard_checks: {}, next: null };
    }
    const sameProject = Boolean(previous && previous.session.project_id === session.project_id);
    const newerProject = sameProject && (previous.project?.revision ?? -1) > (data.project?.revision ?? -1);
    const jobs = new Map(sameProject ? (previous.jobs || []).map(job => [job.id, job]) : []);
    for (const job of data.jobs || []) {
      const saved = jobs.get(job.id);
      if (!saved || (job.revision ?? 0) >= (saved.revision ?? 0)) jobs.set(job.id, job);
    }
    const result = { ...data, session, jobs: [...jobs.values()],
      ...(newerProject ? { project: previous.project, next: previous.next,
        cast_reference_states: previous.cast_reference_states,
        cast_confirmation_keys: previous.cast_confirmation_keys,
        storyboard_checks: previous.storyboard_checks,
        production_estimate: previous.production_estimate } : {}) };
    this.snapshots.set(session.id, result);
    return result;
  }
}
