export default function DashboardPage() {
  return (
    <>
      <h1>Dashboard</h1>
      <p className="placeholder">
        Placeholder (Phase 1). Will show pipeline status, active jobs and recent
        shorts once the backend API is wired up. Backend health endpoint:{' '}
        <code>GET http://127.0.0.1:8750/health</code>.
      </p>
    </>
  );
}
