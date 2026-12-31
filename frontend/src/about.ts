// Copyright 2026 C Lombard
// SPDX-License-Identifier: Apache-2.0

// ============================================================
// NOTE: All changes MUST conform to frontend/frontend-design.md.
// Changes to the design document must be approved before implementation.
// ============================================================

// ============================================================
// About dialog (design §18, v9.5 — #110) — modal overlay showing
// the copyright line, the Apache-2.0 licence summary and a toggle
// for the full licence text (inlined from the repo-root
// LICENCE.txt at build time via esbuild's text loader).
//
// The dialog is a stateless action: it does not route through
// setView(), does not touch URL/history state and does not
// interact with the §5 panel mutual exclusion.
// ============================================================

import LICENCE_TEXT from "../../LICENCE.txt";
import {
  aboutBtn,
  aboutViewPanel,
  aboutCloseBtn,
  aboutLicenceBtn,
  aboutLicenceTextEl,
} from "./dom-refs";

const LICENCE_BTN_SHOW = "Show full licence text";
const LICENCE_BTN_HIDE = "Hide full licence text";

// ------------------------------------------------------------------
// Open / close
// ------------------------------------------------------------------
export function openAbout(): void {
  // Always start from the summary view (design §18.4)
  aboutLicenceTextEl.style.display = "none";
  aboutLicenceBtn.textContent = LICENCE_BTN_SHOW;
  aboutViewPanel.classList.add("visible");
}

export function closeAbout(): void {
  aboutViewPanel.classList.remove("visible");
}

export function isAboutOpen(): boolean {
  return aboutViewPanel.classList.contains("visible");
}

// ------------------------------------------------------------------
// Full licence text toggle
// ------------------------------------------------------------------
function toggleLicenceText(): void {
  const hidden = aboutLicenceTextEl.style.display === "none";
  aboutLicenceTextEl.style.display = hidden ? "" : "none";
  aboutLicenceBtn.textContent = hidden ? LICENCE_BTN_HIDE : LICENCE_BTN_SHOW;
}

// ------------------------------------------------------------------
// Wiring — called once from app.ts init
// ------------------------------------------------------------------
export function wireAboutDialog(): void {
  // Populate the full licence text once (design §18.3)
  aboutLicenceTextEl.textContent = LICENCE_TEXT;

  aboutBtn.addEventListener("click", openAbout);
  aboutCloseBtn.addEventListener("click", closeAbout);
  aboutLicenceBtn.addEventListener("click", toggleLicenceText);

  // Backdrop click — only when the click target is the overlay itself,
  // not a child of the card (design §18.4)
  aboutViewPanel.addEventListener("click", (e: MouseEvent) => {
    if (e.target === aboutViewPanel) closeAbout();
  });

  // Escape key — closes the dialog while it is open (design §18.4)
  document.addEventListener("keydown", (e: KeyboardEvent) => {
    if (e.key === "Escape" && isAboutOpen()) closeAbout();
  });
}
