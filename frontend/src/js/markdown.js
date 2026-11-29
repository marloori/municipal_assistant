/**
 * Tiny Markdown renderer for the user guides (frontend/src/manuals/) and the
 * information notice (frontend/src/legal/).
 *
 * Supports only what those texts need: headings (#, ##, ###), paragraphs,
 * "-" / "*" and "1." lists (one line per item), "> " notes, **bold**, `code`
 * and [links](https://...). Output is built with el(), so any HTML written in
 * a text is shown as text and never executed. Links must be absolute https
 * URLs; any other target (javascript:, data:, relative paths) stays plain text.
 *
 * Why not a library: it would need a CDN (the release machine may be offline,
 * and the CSP allows only our own scripts) or a build step, plus an HTML
 * sanitiser to stay safe.
 */
import { el } from "./dom.js";

const HEADING = /^(#{1,3})\s+(.*)$/;
const UNORDERED_ITEM = /^[-*]\s+(.*)$/;
const ORDERED_ITEM = /^\d+[.)]\s+(.*)$/;
const QUOTE = /^>\s?(.*)$/;
const INLINE_TOKEN = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\))/;
const LINK = /^\[([^\]]+)\]\(([^)\s]+)\)$/;
const SAFE_URL = /^https:\/\/[^\s]+$/;

// The page and the dialog own h1 and h2, so guide headings start at h3.
const HEADING_TAGS = Object.freeze({ 1: "h3", 2: "h4", 3: "h5" });

/**
 * Split one line of text into inline tokens.
 *
 * @param {string} text
 * @returns {{type: "text"|"strong"|"code"|"link", text: string, href?: string}[]}
 */
export function parseInline(text) {
  return text
    .split(INLINE_TOKEN)
    .filter((part) => part !== "")
    .map((part) => {
      if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) return { type: "strong", text: part.slice(2, -2) };
      if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) return { type: "code", text: part.slice(1, -1) };
      const link = part.match(LINK);
      if (link && SAFE_URL.test(link[2])) return { type: "link", text: link[1], href: link[2] };
      return { type: "text", text: part };
    });
}

/**
 * Parse Markdown source into blocks.
 *
 * @param {string} source
 * @returns {object[]} Blocks: heading {level, inlines}, paragraph {inlines},
 *   list {ordered, items: inlines[]}, quote {inlines}.
 */
export function parseMarkdown(source) {
  const blocks = [];
  let paragraphLines = [];
  let quoteLines = [];
  let list = null;

  const flush = () => {
    if (paragraphLines.length > 0) blocks.push({ type: "paragraph", inlines: parseInline(paragraphLines.join(" ")) });
    if (quoteLines.length > 0) blocks.push({ type: "quote", inlines: parseInline(quoteLines.join(" ")) });
    if (list) blocks.push(list);
    paragraphLines = [];
    quoteLines = [];
    list = null;
  };

  for (const rawLine of source.replace(/\r\n?/g, "\n").split("\n")) {
    const line = rawLine.trim();
    if (line === "") {
      flush();
      continue;
    }

    const heading = line.match(HEADING);
    if (heading) {
      flush();
      blocks.push({ type: "heading", level: heading[1].length, inlines: parseInline(heading[2]) });
      continue;
    }

    const ordered = line.match(ORDERED_ITEM);
    const unordered = line.match(UNORDERED_ITEM);
    if (ordered || unordered) {
      const isOrdered = Boolean(ordered);
      if (!list || list.ordered !== isOrdered) {
        flush();
        list = { type: "list", ordered: isOrdered, items: [] };
      }
      list.items.push(parseInline((ordered ?? unordered)[1]));
      continue;
    }

    const quote = line.match(QUOTE);
    if (quote) {
      if (quoteLines.length === 0) flush();
      quoteLines.push(quote[1]);
      continue;
    }

    // A plain line continues the current paragraph; after a list or a note it starts a new one.
    if (list || quoteLines.length > 0) flush();
    paragraphLines.push(line);
  }
  flush();
  return blocks;
}

function renderInlines(inlines) {
  return inlines.map((token) => {
    if (token.type === "strong") return el("strong", {}, token.text);
    if (token.type === "code") return el("code", {}, token.text);
    if (token.type === "link") {
      // A new tab keeps the user's place; noopener stops the new page from reaching back into this one.
      return el("a", { href: token.href, target: "_blank", rel: "noopener noreferrer" }, token.text);
    }
    return token.text; // el() inserts strings as text nodes
  });
}

/**
 * Render Markdown source to DOM nodes, ready to append.
 *
 * @param {string} source
 * @returns {HTMLElement[]}
 */
export function renderMarkdown(source) {
  return parseMarkdown(source).map((block) => {
    switch (block.type) {
      case "heading":
        return el(HEADING_TAGS[block.level], {}, renderInlines(block.inlines));
      case "list":
        return el(block.ordered ? "ol" : "ul", {}, block.items.map((item) => el("li", {}, renderInlines(item))));
      case "quote":
        return el("blockquote", {}, renderInlines(block.inlines));
      default:
        return el("p", {}, renderInlines(block.inlines));
    }
  });
}
