import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "LectureForge — Presentation compiler",
  description: "Plan, generate, revise, and download editable lecture presentations.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
