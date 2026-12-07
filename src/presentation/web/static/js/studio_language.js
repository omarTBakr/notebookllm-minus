// "Which language should this be in?": asked before a new slide deck or
// infographic. The sources can be in any language; the set is written in the
// one picked here. The last choice (or the interface's language) is the one
// already highlighted, and remembered per tile.

import { $ } from "./dom.js";
import { currentLang } from "./i18n.js";

/**
 * Wire one tile's question. *panel* is the panel's id, *ask* the question's
 * container, *attr* the buttons' data attribute ("slide-lang" for
 * data-slide-lang), *key* where the choice is remembered, *choosingClass* the
 * class that hides the rest of the panel while asking. *onPick* gets "en" or "ar".
 *
 * Returns { ask, hide }.
 */
export function languageQuestion({ panel, ask, attr, key, choosingClass, onPick }) {
  const buttons = () => document.querySelectorAll(`[data-${attr}]`);

  function show(on) {
    $(panel)?.classList.toggle(choosingClass, on);
    const box = $(ask);
    if (box) box.hidden = !on;
    if (on) box?.querySelector(".is-picked")?.focus();
  }

  for (const button of buttons()) {
    button.addEventListener("click", () => {
      const language = button.getAttribute(`data-${attr}`);
      localStorage.setItem(key, language);
      show(false);
      onPick(language);
    });
  }

  return {
    ask() {
      const last = localStorage.getItem(key) || currentLang();
      for (const button of buttons()) {
        button.classList.toggle("is-picked", button.getAttribute(`data-${attr}`) === last);
      }
      show(true);
    },
    hide() {
      show(false);
    },
  };
}
