// Tests for the Markdown parser of the user guides and the notice. Run: node --test frontend/tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { parseInline, parseMarkdown } from "../src/js/markdown.js";

const text = (value) => ({ type: "text", text: value });

describe("parseInline", () => {
  it("recognises bold and code", () => {
    assert.deepEqual(parseInline("Press **Send** or type `confirm`."), [
      text("Press "),
      { type: "strong", text: "Send" },
      text(" or type "),
      { type: "code", text: "confirm" },
      text("."),
    ]);
  });

  it("leaves unmatched markers as plain text", () => {
    assert.deepEqual(parseInline("a ** b ` c"), [text("a ** b ` c")]);
    assert.deepEqual(parseInline("****"), [text("****")]);
  });

  it("keeps HTML as literal text (it is never interpreted)", () => {
    assert.deepEqual(parseInline("<img src=x onerror=alert(1)>"), [text("<img src=x onerror=alert(1)>")]);
  });

  it("recognises https links", () => {
    assert.deepEqual(parseInline("See [EUR-Lex](https://eur-lex.europa.eu/eli/reg/2024/1689/oj)."), [
      text("See "),
      { type: "link", text: "EUR-Lex", href: "https://eur-lex.europa.eu/eli/reg/2024/1689/oj" },
      text("."),
    ]);
  });

  it("keeps any other link target as plain text", () => {
    for (const target of ["javascript:alert(1)", "data:text/html,x", "http://example.org", "/api/admin/users", "JAVASCRIPT:x"]) {
      const source = `[click](${target})`;
      const tokens = parseInline(source);
      assert.ok(tokens.every((token) => token.type === "text"), target);
      assert.equal(tokens.map((token) => token.text).join(""), source);
    }
  });

  it("does not mistake legal references for links", () => {
    assert.deepEqual(parseInline("GDPR Art. 6(1)(e) and Art. 50(5)"), [text("GDPR Art. 6(1)(e) and Art. 50(5)")]);
  });
});

describe("parseMarkdown", () => {
  it("parses headings by level", () => {
    const blocks = parseMarkdown("# One\n## Two\n### Three");
    assert.deepEqual(
      blocks.map((block) => [block.type, block.level]),
      [
        ["heading", 1],
        ["heading", 2],
        ["heading", 3],
      ],
    );
  });

  it("joins consecutive lines into one paragraph and splits on blank lines", () => {
    const blocks = parseMarkdown("first line\nsecond line\n\nnew paragraph");
    assert.equal(blocks.length, 2);
    assert.deepEqual(blocks[0], { type: "paragraph", inlines: [text("first line second line")] });
  });

  it("groups list items and separates ordered from unordered lists", () => {
    const blocks = parseMarkdown("- a\n* b\n1. one\n2) two");
    assert.equal(blocks.length, 2);
    assert.deepEqual(blocks[0], { type: "list", ordered: false, items: [[text("a")], [text("b")]] });
    assert.equal(blocks[1].ordered, true);
    assert.equal(blocks[1].items.length, 2);
  });

  it("does not mistake a bold line start for a list item", () => {
    assert.equal(parseMarkdown("**Note** this")[0].type, "paragraph");
  });

  it("ends a list when a plain line follows", () => {
    const blocks = parseMarkdown("- item\nafter the list");
    assert.deepEqual(
      blocks.map((block) => block.type),
      ["list", "paragraph"],
    );
  });

  it("parses notes and handles Windows line endings", () => {
    const blocks = parseMarkdown("> careful\r\n> here\r\n\r\ntext");
    assert.deepEqual(blocks[0], { type: "quote", inlines: [text("careful here")] });
    assert.equal(blocks[1].type, "paragraph");
  });

  it("parses both shipped guides into a title and several sections", () => {
    for (const name of ["helpdesk", "citizen"]) {
      const source = readFileSync(new URL(`../src/manuals/${name}.md`, import.meta.url), "utf8");
      const headings = parseMarkdown(source).filter((block) => block.type === "heading");
      assert.equal(headings[0].level, 1, `${name}: first heading must be the title`);
      assert.ok(headings.length >= 3, `${name}: expected several sections`);
    }
  });

  it("parses the notice texts, whose links all point to https sites", () => {
    for (const name of ["ai-notice-v1", "ai-notice-v1-full"]) {
      const source = readFileSync(new URL(`../src/legal/${name}.md`, import.meta.url), "utf8");
      const blocks = parseMarkdown(source);
      assert.equal(blocks[0].type, "heading", `${name}: starts with its title`);
      const inlines = blocks.flatMap((block) => (block.type === "list" ? block.items.flat() : block.inlines));
      const written = (source.match(/\]\(/g) ?? []).length;
      const links = inlines.filter((token) => token.type === "link");
      assert.equal(links.length, written, `${name}: every [text](url) must render as a link`);
      assert.ok(links.every((link) => link.href.startsWith("https://")));
    }
  });
});
