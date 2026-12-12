/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

export function createJobCancellation(api) {
  const pending = new Map();
  const accepted = new Map();
  function request(path, jobsFrom) {
    if (pending.has(path)) return pending.get(path);
    const operation = api.json(path, {}, { signal: AbortSignal.timeout(10000) }).then(result => {
      for (const job of jobsFrom(result)) {
        if (job.cancel_requested && job.revision >= (accepted.get(job.id)?.revision ?? -1))
          accepted.set(job.id, job);
      }
      return result;
    }).finally(() => pending.delete(path));
    pending.set(path, operation);
    return operation;
  }
  return {
    cancel(id) {
      return request(`/api/jobs/${encodeURIComponent(id)}/cancel`, job => [job]);
    },
    cancelProject(id) {
      return request(`/api/projects/${encodeURIComponent(id)}/jobs/cancel`, result => result.jobs);
    },
    reconcile(data) {
      if (!data?.jobs) return data;
      return { ...data, jobs: data.jobs.map(job => {
        const update = accepted.get(job.id);
        return update && (job.revision ?? 0) <= update.revision ? update : job;
      }) };
    },
  };
}
