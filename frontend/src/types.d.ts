// Copyright 2026 C Lombard
// SPDX-License-Identifier: Apache-2.0

// Ambient module declaration for text-file imports bundled with esbuild's
// text loader (`--loader:.txt=text`) — used by about.ts to inline the
// repo-root LICENCE.txt at build time (design §18.3, v9.5 — #110).
declare module "*.txt" {
  const content: string;
  export default content;
}
