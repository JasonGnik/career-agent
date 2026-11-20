import type { Metadata } from "next";
import "@fontsource/outfit/400.css";
import "@fontsource/outfit/500.css";
import "@fontsource/outfit/600.css";
import "@fontsource/outfit/700.css";
import "@fontsource/sarina/400.css";
import "@fontsource/jetbrains-mono/400.css";
import "./globals.css";
import "./butter.css";
import "./feedback-applications.css";
import { Providers } from "./providers";

export const metadata: Metadata = { title: "Career Agent · Agent Workspace", description: "An evidence-first workspace for your job search." };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en" data-theme="light" data-astryx-theme="butter"><body><Providers>{children}</Providers></body></html>;
}
