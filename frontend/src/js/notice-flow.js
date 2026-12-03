/**
 * The information notice in the UI: which page to show, and how to display the texts (D-023).
 *
 * Every user acknowledges the notice in force before using the assistant. The
 * server enforces it: the UI-only endpoints answer 403 "notice_required" until
 * then. These helpers only send the user to the right page and render the texts.
 *
 * Kept free of page start-up code, so the tests can import it in Node.
 */
import { clear, el } from "./dom.js";
import { ApiError } from "./errors.js";
import { renderMarkdown } from "./markdown.js";

export const NOTICE_REQUIRED = "notice_required";
export const NOTICE_OUTDATED = "notice_outdated";

/** True for the server's answer "acknowledge the notice first". */
export function isNoticeRequired(error) {
  return error instanceof ApiError && error.status === 403 && error.message === NOTICE_REQUIRED;
}

/** True when the page showed an older notice than the one in force. */
export function isNoticeOutdated(error) {
  return error instanceof ApiError && error.status === 409 && error.message === NOTICE_OUTDATED;
}

/**
 * The page a signed-in user goes to: the assistant, or the notice first.
 *
 * @param {{notice?: {version: string, acknowledged: boolean} | null}} user - From login or /api/auth/me.
 * @returns {"app.html"|"notice.html"} A missing notice state also leads to the notice page, which explains it.
 */
export function pageAfterSignIn(user) {
  return user?.notice?.acknowledged === true ? "app.html" : "notice.html";
}

/**
 * Whether "Continue" may be pressed: the box is ticked, the text was shown, and nothing is running.
 *
 * @param {{checked: boolean, textShown: boolean, busy: boolean}} state
 */
export function canContinue({ checked, textShown, busy }) {
  return checked === true && textShown === true && busy !== true;
}

/**
 * Wrap an API object so that a "notice_required" answer calls `onNoticeRequired`.
 *
 * This happens when a new notice version is published while someone is signed
 * in. The error is still thrown, so the caller's own handling runs as usual.
 *
 * @param {Record<string, Function>} api - The mock or HTTP API from api.js.
 * @param {() => void} onNoticeRequired - Usually: go to the notice page.
 */
export function guardNotice(api, onNoticeRequired) {
  const guarded = {};
  for (const [name, method] of Object.entries(api)) {
    guarded[name] = async (...args) => {
      try {
        return await method(...args);
      } catch (error) {
        if (isNoticeRequired(error)) onNoticeRequired();
        throw error;
      }
    };
  }
  return guarded;
}

/**
 * Fetch a notice text (Markdown) and render it into `container` as text-only DOM.
 *
 * Fetched without the cache, so the text shown is the one the server serves now.
 *
 * @returns {Promise<boolean>} True when the text is on screen.
 */
export async function showNoticeText(container, url, fetchText = defaultFetchText) {
  clear(container);
  container.append(el("p", { className: "muted" }, "Loading the notice..."));
  try {
    const source = await fetchText(url);
    clear(container);
    container.append(...renderMarkdown(source));
    return true;
  } catch (error) {
    clear(container);
    container.append(el("p", { className: "notice notice-error" }, `The notice could not be loaded: ${error.message}`));
    return false;
  }
}

async function defaultFetchText(url) {
  const httpResponse = await fetch(url, { cache: "no-store" });
  if (!httpResponse.ok) throw new Error(`HTTP ${httpResponse.status}`);
  return httpResponse.text();
}
