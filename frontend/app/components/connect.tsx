"use client";

import { useEffect, useState } from "react";
import type { Connector } from "../lib/api";

/**
 * OAuth-style connect button. Honest by construction:
 * - OAuth configured on the backend -> full-page redirect to the
 *   provider's real authorize screen (via the backend start endpoint).
 * - Not configured -> setup panel naming the missing operator env vars.
 * It never simulates a successful connection.
 */
export function ConnectButton({
  connector,
  apiUrl,
  label,
}: {
  connector: Connector;
  apiUrl: string;
  label: string;
}) {
  const [open, setOpen] = useState(false);
  const oauth = connector.oauth;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    if (open) window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const onClick = () => {
    if (oauth?.configured) {
      window.location.href = `${apiUrl}${oauth.start_path}`;
    } else {
      setOpen(true);
    }
  };

  return (
    <>
      <button type="button" className="btn btn-primary btn-sm" onClick={onClick}>
        {label}
      </button>
      {open && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={`Connect ${connector.name}`}
          onClick={() => setOpen(false)}
        >
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h2>Connect {connector.name}</h2>
            <p>
              {oauth
                ? "OAuth isn’t configured on this deployment yet. A workspace admin needs to register the app and set:"
                : connector.next_step}
            </p>
            {oauth && oauth.missing_env.length > 0 && (
              <div className="env-list">
                {oauth.missing_env.map((v) => (
                  <span key={v}>{v}</span>
                ))}
              </div>
            )}
            <p className="small muted">
              Once configured, this button opens {connector.name}’s own
              authorization screen. LiftLoop only reads spend — platform-claimed
              conversions are never ingested.
            </p>
            <div className="modal-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setOpen(false)}
              >
                Got it
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
