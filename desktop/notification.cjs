function notificationBody(sessionId, runId, status) {
  if (typeof sessionId !== "string" || !/^[A-Za-z0-9._-]{1,256}$/.test(sessionId)) return null;
  if (typeof runId !== "string" || !/^[A-Za-z0-9._-]{1,256}$/.test(runId)) return null;
  if (status === "approval") return "A task needs your approval.";
  if (status === "completed") return "A task has completed.";
  if (status === "failed") return "A task needs attention.";
  return null;
}

module.exports = { notificationBody };
