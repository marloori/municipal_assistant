// Every form is sent with POST: if a page's script is late or blocked, the browser submits
// the form natively, and a GET would put its fields (passwords included) in the URL, the
// browser history and the server logs. Found by the chat browser check of Step 7b.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

const pages = join(import.meta.dirname, "..", "src");

test("every form in every page uses method=post", () => {
  const forms = [];
  for (const name of readdirSync(pages).filter((file) => file.endsWith(".html"))) {
    const html = readFileSync(join(pages, name), "utf8");
    for (const tag of html.match(/<form\b[^>]*>/g) ?? []) forms.push({ name, tag });
  }
  assert.ok(forms.length >= 7, `expected the known forms, found ${forms.length}`);
  for (const { name, tag } of forms) {
    assert.match(tag, /\bmethod="post"/, `${name}: ${tag}`);
  }
});
