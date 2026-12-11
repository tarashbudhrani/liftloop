import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "LiftLoop — Incrementality, always on",
  description:
    "LiftLoop measures what marketing actually causes: Bayesian MMM, geo incrementality tests, and budget decisions with human approval at every gate.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
