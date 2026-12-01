// The Latentia crest and favicons (frontend/README.md, "Images"): every image a page
// references exists, is light, and is declared with its real size and an alt text; the old
// "L" mark is gone everywhere. Point 6 of docs/plan-pre-release.md.
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

const src = join(import.meta.dirname, "..", "src");
const images = join(src, "images");
const MAX_IMAGE_BYTES = 30 * 1024;

const pages = readdirSync(src)
  .filter((file) => file.endsWith(".html"))
  .map((name) => ({ name, html: readFileSync(join(src, name), "utf8") }));

/** The value of one attribute in a tag, or undefined when the tag has none. */
function attribute(tag, name) {
  const match = tag.match(new RegExp(`\\s${name}="([^"]*)"`));
  return match ? match[1] : undefined;
}

/** Width and height of a PNG (its IHDR chunk) or a JPEG (its start-of-frame segment). */
function imageSize(path) {
  const bytes = readFileSync(path);
  if (bytes.toString("latin1", 1, 4) === "PNG") {
    return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
  }
  assert.ok(bytes[0] === 0xff && bytes[1] === 0xd8, `${path} is neither a PNG nor a JPEG`);
  let offset = 2;
  while (offset + 9 < bytes.length) {
    const marker = bytes[offset + 1];
    // SOF0-SOF15 carry the size; C4 (Huffman tables), C8 and CC are not frames.
    if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) {
      return { width: bytes.readUInt16BE(offset + 7), height: bytes.readUInt16BE(offset + 5) };
    }
    offset += 2 + bytes.readUInt16BE(offset + 2);
  }
  assert.fail(`${path}: no JPEG frame header found`);
}

function tags(pattern) {
  return pages.flatMap(({ name, html }) => (html.match(pattern) ?? []).map((tag) => ({ name, tag })));
}

test("the three main pages show the crest", () => {
  for (const name of ["app.html", "login.html", "notice.html"]) {
    const { html } = pages.find((page) => page.name === name);
    assert.match(html, /<img class="brand-logo[^"]*" src="images\/latentia-logo-\d+\.png"/, name);
  }
});

test("every image exists, has an alt attribute and its real 1x size", () => {
  const imgs = tags(/<img\b[^>]*>/g);
  assert.ok(imgs.length >= 3, `expected the crest on three pages, found ${imgs.length}`);
  for (const { name, tag } of imgs) {
    // An empty alt is deliberate: the visible name follows the crest.
    assert.notEqual(attribute(tag, "alt"), undefined, `${name}: no alt in ${tag}`);
    const file = join(src, attribute(tag, "src"));
    assert.ok(existsSync(file), `${name}: missing ${file}`);
    const { width, height } = imageSize(file);
    assert.equal(Number(attribute(tag, "width")), width, `${name}: width of ${tag}`);
    assert.equal(Number(attribute(tag, "height")), height, `${name}: height of ${tag}`);
  }
});

test("every srcset entry exists, and the 2x file is twice the 1x file", () => {
  for (const { name, tag } of tags(/<img\b[^>]*\ssrcset="[^"]*"[^>]*>/g)) {
    const entries = attribute(tag, "srcset").split(",").map((entry) => entry.trim().split(/\s+/));
    const byDensity = Object.fromEntries(entries.map(([path, density]) => [density, path]));
    assert.equal(byDensity["1x"], attribute(tag, "src"), `${name}: 1x must be the src`);
    for (const path of Object.values(byDensity)) assert.ok(existsSync(join(src, path)), path);
    const one = imageSize(join(src, byDensity["1x"]));
    const two = imageSize(join(src, byDensity["2x"]));
    assert.equal(two.height, 2 * one.height, `${name}: 2x height`);
    assert.ok(Math.abs(two.width - 2 * one.width) <= 1, `${name}: 2x width`);
  }
});

test("every page declares the PNG favicons, at their real sizes", () => {
  for (const { name, html } of pages) {
    const icons = html.match(/<link rel="icon"[^>]*>/g) ?? [];
    assert.equal(icons.length, 2, `${name}: expected the 32 and 64 px favicons`);
    for (const tag of icons) {
      assert.equal(attribute(tag, "type"), "image/png", `${name}: ${tag}`);
      const file = join(src, attribute(tag, "href"));
      assert.ok(existsSync(file), `${name}: missing ${file}`);
      const { width, height } = imageSize(file);
      assert.equal(attribute(tag, "sizes"), `${width}x${height}`, `${name}: ${tag}`);
    }
  }
});

test("every served image is light and used by a page", () => {
  const referenced = pages.map(({ html }) => html).join("\n");
  const files = readdirSync(images);
  assert.ok(files.length > 0);
  for (const file of files) {
    const bytes = statSync(join(images, file)).size;
    assert.ok(bytes <= MAX_IMAGE_BYTES, `${file}: ${bytes} bytes, over ${MAX_IMAGE_BYTES}`);
    assert.ok(referenced.includes(`images/${file}`), `${file} is served but no page uses it`);
  }
});

test("the old L mark is gone from the pages and the styles", () => {
  const css = readFileSync(join(src, "css", "styles.css"), "utf8");
  for (const { name, html } of pages) assert.doesNotMatch(html, /brand-mark|data:image\/svg/, name);
  assert.doesNotMatch(css, /brand-mark/);
});
