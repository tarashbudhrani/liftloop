export default function Loading() {
  return (
    <div className="shell">
      <aside className="sidebar" aria-hidden>
        <div className="brand">
          <div className="brand-mark" />
          <div>
            <div className="brand-name">LiftLoop</div>
            <div className="brand-tag">Incrementality, always on</div>
          </div>
        </div>
      </aside>
      <main className="main">
        <div className="page" aria-label="Loading" aria-busy="true">
          <div className="waking" role="status">
            <div className="waking-spinner" aria-hidden />
            <div>
              <div className="waking-title">
                Waking up the measurement engine…
              </div>
              <div className="waking-sub">
                After a quiet spell the engine sleeps to save resources; the
                first load can take up to a minute. Your data is on its way.
              </div>
            </div>
          </div>
          <div className="skeleton" style={{ height: 34, width: 280, marginBottom: 26 }} />
          <div className="kpis">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="skeleton" style={{ height: 104 }} />
            ))}
          </div>
          <div className="skeleton" style={{ height: 320 }} />
        </div>
      </main>
    </div>
  );
}
