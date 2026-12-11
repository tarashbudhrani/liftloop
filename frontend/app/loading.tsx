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
        <div className="page" aria-label="Loading">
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
