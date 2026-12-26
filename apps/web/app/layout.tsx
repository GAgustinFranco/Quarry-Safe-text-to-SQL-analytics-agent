import type { Metadata } from "next";
import { Archivo, Red_Hat_Mono } from "next/font/google";
import type { ReactNode } from "react";

import "./globals.css";

// Downloaded at build time and served from our own origin; the width axis is used by headings.
const archivo = Archivo({ subsets: ["latin"], axes: ["wdth"], variable: "--font-archivo" });
const redHatMono = Red_Hat_Mono({ subsets: ["latin"], variable: "--font-red-hat-mono" });

export const metadata: Metadata = {
  title: "Quarry",
  description: "Ask your database in plain English. Safely.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${archivo.variable} ${redHatMono.variable}`}>
      <body>{children}</body>
    </html>
  );
}
