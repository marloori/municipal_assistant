/**
 * Hold-to-reveal button inside password fields.
 *
 * While the eye button is held down (mouse, finger, or Space/Enter on the keyboard), the
 * field shows its text; it goes back to dots on release, when the pointer is cancelled,
 * when focus leaves the button or the field, and when the form is submitted. Nothing is
 * ever left readable, which matters on a shared front-desk screen.
 *
 * The button is built with DOM calls only (no innerHTML; the page's CSP forbids inline
 * code anyway) and is type="button", so it never submits the form.
 */

const SVG_NS = "http://www.w3.org/2000/svg";
const REVEAL_KEYS = new Set([" ", "Enter"]);

/** An eye outline, drawn with the text colour; hidden from screen readers (the button has a label). */
function eyeIcon() {
  const svg = document.createElementNS(SVG_NS, "svg");
  for (const [name, value] of Object.entries({
    viewBox: "0 0 24 24",
    width: "20",
    height: "20",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.8",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
    focusable: "false",
  })) {
    svg.setAttribute(name, value);
  }
  const outline = document.createElementNS(SVG_NS, "path");
  outline.setAttribute("d", "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z");
  const pupil = document.createElementNS(SVG_NS, "circle");
  for (const [name, value] of Object.entries({ cx: "12", cy: "12", r: "3" })) pupil.setAttribute(name, value);
  svg.append(outline, pupil);
  return svg;
}

/**
 * Wrap one password input and add the hold-to-reveal button inside its box.
 *
 * @param {HTMLInputElement} input - A password input, already in the page.
 * @returns {HTMLButtonElement|null} The button, or null if the input already has one.
 */
export function addRevealButton(input) {
  if (input.dataset.reveal === "ready") return null;
  input.dataset.reveal = "ready";

  const wrapper = document.createElement("span");
  wrapper.className = "password-field";
  input.before(wrapper);
  wrapper.append(input);

  const button = document.createElement("button");
  button.type = "button";
  button.className = "password-reveal";
  button.title = "Hold to show the password";
  button.setAttribute("aria-label", "Show the password while pressed");
  button.setAttribute("aria-pressed", "false");
  if (input.id) button.setAttribute("aria-controls", input.id);
  button.append(eyeIcon());
  wrapper.append(button);

  const show = () => {
    input.type = "text";
    button.setAttribute("aria-pressed", "true");
  };
  const hide = () => {
    input.type = "password";
    button.setAttribute("aria-pressed", "false");
  };

  button.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault(); // the focus, and the caret, stay in the field
    button.setPointerCapture?.(event.pointerId); // the release is seen even off the button
    show();
  });
  for (const type of ["pointerup", "pointercancel", "lostpointercapture", "blur"]) {
    button.addEventListener(type, hide);
  }
  button.addEventListener("mousedown", (event) => event.preventDefault());
  button.addEventListener("contextmenu", (event) => event.preventDefault()); // long press on touch
  button.addEventListener("keydown", (event) => {
    if (!REVEAL_KEYS.has(event.key)) return;
    event.preventDefault();
    if (!event.repeat) show();
  });
  button.addEventListener("keyup", (event) => {
    if (REVEAL_KEYS.has(event.key)) hide();
  });
  input.addEventListener("blur", hide);
  input.form?.addEventListener("submit", hide, { capture: true });
  return button;
}

/** Add the button to every password field under `root`. */
export function enhancePasswordFields(root = document) {
  for (const input of root.querySelectorAll('input[type="password"]')) addRevealButton(input);
}
