import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "Always-On Incrementality Agent",
  description:
    "Human-in-the-loop experiment agent over Bayesian MMM + incrementality testing. Sample data is labelled SAMPLE everywhere.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="topbar">
          <div className="brand">Always-On Incrementality Agent</div>
          <nav className="nav">
            <span className="nav-active">Workspaces</span>
            <a href="#channel-truth" style={{ color: "inherit", textDecoration: "none" }}>
              Channel Truth
            </a>
            <span className="nav-soon" title="Coming in later build steps">
              Test Proposals
            </span>
            <span className="nav-soon" title="Coming in later build steps">
              Live Tests
            </span>
            <span className="nav-soon" title="Coming in later build steps">
              Decision Memos
            </span>
          </nav>
        </header>
        <main className="page">{children}</main>
      </body>
    </html>
  );
}
