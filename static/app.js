const state = {
  runId: null,
  stages: {},
};

const stageOrder = ["pm", "architecture", "design", "developer"];
const buttons = {
  pm: document.querySelector("#pmButton"),
  architecture: document.querySelector("#architectureButton"),
  design: document.querySelector("#designButton"),
  developer: document.querySelector("#developerButton"),
};
const outputBox = document.querySelector("#outputBox");
const outputTitle = document.querySelector("#outputTitle");
const outputLink = document.querySelector("#outputLink");
const runBadge = document.querySelector("#runBadge");

function setBusy(stage, busy) {
  buttons[stage].disabled = busy;
  buttons[stage].textContent = busy ? "Running..." : buttonText(stage);
}

function buttonText(stage) {
  return {
    pm: "Run PM Agent",
    architecture: "Load in Architecture Agent",
    design: "Load in Design Agent",
    developer: "Load in Developer Agent",
  }[stage];
}

function renderStage(stage, status) {
  const card = document.querySelector(`#stage-${stage}`);
  card.classList.toggle("complete", status === "complete");
  card.classList.toggle("active", status === "active");
}

function unlockNext(stage) {
  const currentIndex = stageOrder.indexOf(stage);
  stageOrder.forEach((name, index) => {
    if (index <= currentIndex) renderStage(name, "complete");
    if (index === currentIndex + 1) renderStage(name, "active");
  });
  const next = stageOrder[currentIndex + 1];
  if (next) buttons[next].disabled = false;
}

function showOutput(stage, response) {
  outputTitle.textContent = `${stage[0].toUpperCase()}${stage.slice(1)} output`;
  outputBox.textContent = JSON.stringify(response.result || response, null, 2);
  if (response.output_file) {
    const relative = response.output_file.split("\\outputs\\").pop()?.replaceAll("\\", "/");
    if (relative) {
      outputLink.href = `/outputs/${relative}`;
      outputLink.hidden = false;
    }
  }
}

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || `Request failed with ${response.status}`);
  }
  return data;
}

async function runPm() {
  const prompt = document.querySelector("#userPrompt").value.trim();
  if (!prompt) {
    outputBox.textContent = "Enter a user prompt first.";
    return;
  }
  setBusy("pm", true);
  try {
    const response = await postJson("/api/run/pm", {user_prompt: prompt});
    state.runId = response.run_id;
    runBadge.textContent = response.run_id;
    state.stages.pm = response;
    unlockNext("pm");
    showOutput("pm", response);
  } catch (error) {
    outputBox.textContent = error.message;
  } finally {
    setBusy("pm", false);
  }
}

async function runStage(stage) {
  if (!state.runId) return;
  setBusy(stage, true);
  try {
    const response = await postJson(`/api/run/${stage}`, {run_id: state.runId});
    state.stages[stage] = response;
    unlockNext(stage);
    showOutput(stage, response);
  } catch (error) {
    outputBox.textContent = error.message;
  } finally {
    setBusy(stage, false);
  }
}

buttons.pm.addEventListener("click", runPm);
buttons.architecture.addEventListener("click", () => runStage("architecture"));
buttons.design.addEventListener("click", () => runStage("design"));
buttons.developer.addEventListener("click", () => runStage("developer"));

