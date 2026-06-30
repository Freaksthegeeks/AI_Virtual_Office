figma.showUI(__html__, { width: 420, height: 460 });

function hexToPaint(hex) {
  const fallback = { r: 0.95, g: 0.97, b: 0.99 };
  if (!hex || typeof hex !== "string") {
    return { type: "SOLID", color: fallback };
  }
  let value = hex.replace("#", "");
  if (value.length === 3) {
    value = value.split("").map((char) => char + char).join("");
  }
  if (value.length !== 6) {
    return { type: "SOLID", color: fallback };
  }
  return {
    type: "SOLID",
    color: {
      r: parseInt(value.slice(0, 2), 16) / 255,
      g: parseInt(value.slice(2, 4), 16) / 255,
      b: parseInt(value.slice(4, 6), 16) / 255,
    },
  };
}

function makeFrame(node, parent, xOffset, yOffset) {
  const frame = figma.createFrame();
  frame.name = node.name || node.nodeType || "Frame";
  frame.x = (node.x || 0) + xOffset;
  frame.y = (node.y || 0) + yOffset;
  frame.resize(Math.max(node.w || 240, 1), Math.max(node.h || 120, 1));
  frame.fills = [hexToPaint(node.backgroundHex || node.fillHex || "#ffffff")];
  frame.strokes = node.strokeHex ? [hexToPaint(node.strokeHex)] : [];
  frame.cornerRadius = node.nodeType === "SCREEN_FRAME" ? 0 : 8;
  parent.appendChild(frame);
  return frame;
}

function makeText(label, parent, x, y, w, colorHex) {
  const text = figma.createText();
  text.name = "Label";
  text.x = x;
  text.y = y;
  text.resize(Math.max(w, 80), 48);
  text.characters = label || "Component";
  text.fontSize = 14;
  text.fills = [hexToPaint(colorHex || "#0f172a")];
  parent.appendChild(text);
  return text;
}

async function drawComponent(node, parent) {
  const frame = makeFrame(node, parent, 0, 0);
  frame.fills = [hexToPaint(node.fillHex || "#ffffff")];
  makeText(node.label || node.name, frame, 12, 12, Math.max((node.w || 240) - 24, 80), node.textHex);

  if (node.nodeType === "TABLE" && Array.isArray(node.columns)) {
    makeText(node.columns.join(" | "), frame, 12, 58, Math.max((node.w || 240) - 24, 80), node.textHex);
  }

  if (node.nodeType === "FORM" && Array.isArray(node.fields)) {
    makeText(node.fields.map((field) => `[ ] ${field}`).join("\n"), frame, 12, 58, Math.max((node.w || 240) - 24, 80), node.textHex);
  }

  return frame;
}

async function drawNode(node, parent, xOffset, yOffset) {
  if (node.nodeType === "SCREEN_FRAME" || node.nodeType === "SECTION_FRAME") {
    const frame = makeFrame(node, parent, xOffset, yOffset);
    const children = Array.isArray(node.children) ? node.children : [];
    for (const child of children) {
      await drawNode(child, frame, 0, 0);
    }
    return frame;
  }
  return drawComponent(node, parent);
}

async function importPayload(payload) {
  await figma.loadFontAsync({ family: "Inter", style: "Regular" }).catch(() => {});
  await figma.loadFontAsync({ family: "Inter", style: "Bold" }).catch(() => {});

  const pages = Array.isArray(payload.pages) ? payload.pages : [];
  if (!pages.length) {
    throw new Error("Payload does not contain pages.");
  }

  let xOffset = 0;
  const created = [];
  for (const page of pages) {
    const framePayload = page.frame;
    if (!framePayload) {
      continue;
    }
    const frame = await drawNode(framePayload, figma.currentPage, xOffset, 0);
    created.push(frame);
    xOffset += (framePayload.w || 1440) + 120;
  }

  if (!created.length) {
    throw new Error("No frames were created.");
  }

  figma.currentPage.selection = created;
  figma.viewport.scrollAndZoomIntoView(created);
  figma.notify(`Imported ${created.length} frame(s) for ${payload.project || "project"}.`);
}

figma.ui.onmessage = async (message) => {
  if (message.type !== "import-payload") {
    return;
  }
  try {
    await importPayload(message.payload);
  } catch (error) {
    figma.notify(error.message, { error: true });
  }
};

