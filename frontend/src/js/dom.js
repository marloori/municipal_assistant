/**
 * Minimal DOM builder.
 *
 * Children that are strings become text nodes, so model output and user input
 * are never parsed as HTML (XSS). Do not add an innerHTML path to this module.
 */

/**
 * Create an element.
 *
 * @param {string} tag - Element name, e.g. "li".
 * @param {Record<string, unknown>} [attributes] - `className`, `dataset` or plain
 *   attributes; `false`, `null` and `undefined` values are skipped.
 * @param {...(Node|string|number|null|false|Array)} children - Nodes or text.
 * @returns {HTMLElement}
 */
export function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === false || value === null || value === undefined) continue;
    if (name === "className") node.className = String(value);
    else if (name === "dataset") Object.assign(node.dataset, value);
    else node.setAttribute(name, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Remove every child of a node. */
export function clear(node) {
  node.replaceChildren();
}

/**
 * Open a native <dialog> as a modal and give focus back to its opener on close.
 *
 * The browser keeps focus inside the dialog and closes it with Esc. Focus is
 * returned explicitly as well, because not every browser restores it
 * (accessibility: keyboard users must not lose their place).
 *
 * @param {HTMLDialogElement} dialog
 */
export function openDialog(dialog) {
  if (dialog.open) return;
  const opener = document.activeElement;
  dialog.addEventListener(
    "close",
    () => {
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    },
    { once: true },
  );
  dialog.showModal();
}
