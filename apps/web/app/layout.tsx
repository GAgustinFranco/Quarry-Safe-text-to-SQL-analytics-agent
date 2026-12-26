import type { Metadata, Viewport } from "next";
import { Archivo, Red_Hat_Mono } from "next/font/google";
import type { ReactNode } from "react";

import { SiteHeader } from "@/app/components/SiteHeader";
import { THEME_SCRIPT } from "@/lib/theme";

import "./globals.css";

// Downloaded at build time and served from our own origin; the width axis is used by headings.
const archivo = Archivo({ subsets: ["latin"], axes: ["wdth"], variable: "--font-archivo" });
const redHatMono = Red_Hat_Mono({ subsets: ["latin"], variable: "--font-red-hat-mono" });

export const metadata: Metadata = {
  title: { default: "Quarry: ask your database in plain English", template: "%s | Quarry" },
  description:
    "Quarry turns a question into SQL, checks it, runs it read-only on PostgreSQL and shows a table and a chart.",
  applicationName: "Quarry",
  openGraph: { type: "website", siteName: "Quarry" },
};

// On Android the keyboard shrinks the page instead of covering it, so the composer stays in view.
export const viewport: Viewport = { interactiveWidget: "resizes-content" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // The script sets data-theme before hydration, which React would otherwise report as a mismatch.
    <html lang="en" className={`${archivo.variable} ${redHatMono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>
        <SiteHeader />
        {children}
      </body>
    </html>
  );
}
