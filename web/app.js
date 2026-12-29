"use strict";

const API = "/pwa";
const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------------------
// Application state
// ---------------------------------------------------------------------------

let notifications = [];
let conversations = [];

let activeConversationId = null;
let chatAbortController = null;
let isGenerating = false;

let serviceWorkerRegistration = null;
let deferredInstallPrompt = null;
let refreshInterval = null;
let availableModels = [];
let careerProfileRevision = 0;
let careerProfileLoaded = false;
let careerProfileDirty = false;
let careerProfileData = null;
let jobOpeningsLoaded = false;
let jobDiscoveryRunning = false;
let jobOpeningsSearchTimer = null;
let jobOpeningsPage = 1;
let jobOpeningsPageSize = 10;
let jobOpeningsTotal = 0;
let jobOpeningsRequestSequence = 0;
let resumeBatchPollTimer = null;
let resumeBatchPollInFlight = false;
let smartHomeDevice = null;
let smartHomeStatusInFlight = false;
let smartHomeStatusAbortController = null;
let smartHomeCommandInFlight = false;
let smartHomeDiscoverInFlight = false;
let smartHomeHue = 0;
let smartHomeSaturation = 1;
let smartHomeColourBrightness = 1;

let defaultGenerationSettings = {
  model: null,
  temperature: 0.7,
  reasoning: "off",
  num_predict: 2048,
};

// ---------------------------------------------------------------------------
// Shared utilities
// ---------------------------------------------------------------------------

function toast(message) {
  const element = $("toast");
  element.textContent = message;
  element.classList.add("show");

  setTimeout(() => {
    element.classList.remove("show");
  }, 2800);
}

function setConnection(online, label) {
  const element = $("connectionStatus");

  element.classList.toggle("offline", !online);
  element.innerHTML = `<i></i> ${label}`;
}

function setChatStatus(label, isError = false) {
  const element = $("chatStatus");

  element.classList.toggle("error", isError);
  element.innerHTML = `<i></i> ${label}`;
}

async function api(path, options = {}) {
  // timeoutMs is an app-only option and must not be forwarded to fetch().
  const { timeoutMs = 0, signal: externalSignal, ...fetchOptions } = options;
  const controller = timeoutMs > 0 ? new AbortController() : null;
  let timeoutHandle = null;
  let externalAbortHandler = null;

  if (controller && externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalAbortHandler = () => controller.abort();
      externalSignal.addEventListener("abort", externalAbortHandler, { once: true });
    }
  }
  if (controller && timeoutMs > 0) {
    timeoutHandle = setTimeout(() => controller.abort(), timeoutMs);
  }

  try {
    const response = await fetch(`${API}${path}`, {
      credentials: "same-origin",
      ...fetchOptions,
      ...(controller ? { signal: controller.signal } : (externalSignal ? { signal: externalSignal } : {})),
      headers: {
        ...(fetchOptions.body ? { "Content-Type": "application/json" } : {}),
        ...fetchOptions.headers,
      },
    });

    if (response.status === 401) {
      showPairing();
      throw new Error("Your session has expired. Please pair again.");
    }

    const text = await response.text();
    let result = null;

    try {
      result = text ? JSON.parse(text) : null;
    } catch {
      result = text;
    }

    if (!response.ok) {
      throw new Error(
        result?.detail ||
          result?.message ||
          `Request failed (${response.status})`,
      );
    }

    return result;
  } catch (error) {
    if (controller?.signal.aborted && !externalSignal?.aborted) {
      throw new Error(`Request timed out after ${Math.ceil(timeoutMs / 1000)} seconds. Retry discovery.`);
    }
    throw error;
  } finally {
    if (timeoutHandle !== null) clearTimeout(timeoutHandle);
    if (controller && externalSignal && externalAbortHandler) {
      externalSignal.removeEventListener("abort", externalAbortHandler);
    }
  }
}

// ---------------------------------------------------------------------------
// Model discovery and generation settings
// ---------------------------------------------------------------------------

function normalizeReasoning(value) {
  if (value === true) return "low";
  if (value === false || value == null) return "off";

  return ["low", "medium", "high"].includes(value) ? value : "off";
}

function selectedModelInfo() {
  return availableModels.find((model) => model.name === $("modelSelect").value);
}

function updateReasoningAvailability() {
  const model = selectedModelInfo();
  const select = $("reasoningSelect");
  const supported = Boolean(model?.supports_thinking);

  select.disabled = !supported || isGenerating;

  $("reasoningHelp").textContent = supported
    ? "Control how much reasoning the model uses."
    : "Thinking controls are unavailable for this model.";

  if (!supported) {
    select.value = "off";
  }
}

function updateGenerationSummary() {
  const modelName = $("modelSelect").value || "Server default";
  const reasoning = $("reasoningSelect").value;

  $("generationSettingsSummary").textContent =
    `${modelName} · Thinking ${reasoning}`;
}

function applyGenerationSettings(settings = {}) {
  if (!availableModels.length) return;

  const requestedModel = settings.model || defaultGenerationSettings.model;

  const modelExists = availableModels.some(
    (model) => model.name === requestedModel,
  );

  const selectedModel = modelExists
    ? requestedModel
    : defaultGenerationSettings.model;

  $("modelSelect").value = selectedModel;

  if (settings.model && !modelExists) {
    toast(`Model ${settings.model} is not installed. Using the default model.`);
  }

  const temperature = Number(
    settings.temperature ?? defaultGenerationSettings.temperature,
  );

  $("temperatureInput").value = Math.min(
    2,
    Math.max(0, Number.isFinite(temperature) ? temperature : 0.7),
  );

  $("temperatureValue").textContent = Number(
    $("temperatureInput").value,
  ).toFixed(1);

  const numPredict = Number(
    settings.num_predict ?? defaultGenerationSettings.num_predict,
  );

  $("numPredictInput").value = Math.min(
    8192,
    Math.max(1, Number.isFinite(numPredict) ? numPredict : 2048),
  );

  const model = selectedModelInfo();

  const reasoningValue =
    settings.reasoning !== undefined && settings.reasoning !== null
      ? settings.reasoning
      : model?.default_reasoning;

  $("reasoningSelect").value = normalizeReasoning(reasoningValue);

  updateReasoningAvailability();
  updateGenerationSummary();
}

function readGenerationSettings() {
  if (!availableModels.length) {
    return {};
  }

  const reasoning = $("reasoningSelect").value;

  return {
    model: $("modelSelect").value,
    temperature: Number($("temperatureInput").value),
    reasoning: reasoning === "off" ? false : reasoning,
    num_predict: Math.min(
      8192,
      Math.max(1, Number.parseInt($("numPredictInput").value, 10) || 2048),
    ),
  };
}

async function loadModels() {
  const select = $("modelSelect");

  try {
    const result = await api("/models");

    availableModels = (result.models || []).filter(
      (model) => !model.is_embedding,
    );

    select.replaceChildren();

    for (const model of availableModels) {
      const option = document.createElement("option");
      option.value = model.name;
      option.textContent = model.name;
      select.append(option);
    }

    if (!availableModels.length) {
      throw new Error("No chat models are installed in Ollama.");
    }

    const configuredDefault = result.default_model;

    const defaultModel = availableModels.some(
      (model) => model.name === configuredDefault,
    )
      ? configuredDefault
      : availableModels[0].name;

    const defaultModelInfo = availableModels.find(
      (model) => model.name === defaultModel,
    );

    defaultGenerationSettings = {
      model: defaultModel,
      temperature: result.default_temperature ?? 0.7,
      reasoning: normalizeReasoning(defaultModelInfo?.default_reasoning),
      num_predict: result.default_num_predict ?? 2048,
    };

    select.disabled = false;

    applyGenerationSettings(defaultGenerationSettings);
  } catch (error) {
    availableModels = [];

    select.replaceChildren();

    const option = document.createElement("option");
    option.value = "";
    option.textContent = "Models unavailable";
    select.append(option);
    select.disabled = true;

    $("reasoningSelect").disabled = true;

    $("generationSettingsSummary").textContent = "Using server defaults";

    toast(`Could not load models: ${error.message}`);
  }
}

// Model selection changes the model's default reasoning level.
$("modelSelect").addEventListener("change", () => {
  const model = selectedModelInfo();

  $("reasoningSelect").value = normalizeReasoning(model?.default_reasoning);

  updateReasoningAvailability();
  updateGenerationSummary();
});

$("reasoningSelect").addEventListener("change", updateGenerationSummary);

$("temperatureInput").addEventListener("input", () => {
  $("temperatureValue").textContent = Number(
    $("temperatureInput").value,
  ).toFixed(1);
});

$("numPredictInput").addEventListener("change", () => {
  const value = Number.parseInt($("numPredictInput").value, 10);

  $("numPredictInput").value = Math.min(
    8192,
    Math.max(1, Number.isFinite(value) ? value : 2048),
  );
});

// ---------------------------------------------------------------------------
// Application visibility and navigation
// ---------------------------------------------------------------------------

function showPairing() {
  careerProfileLoaded = false;
  careerProfileDirty = false;
  $("pairingView").classList.remove("hidden");
  $("appView").classList.add("hidden");

  setConnection(false, "Not paired");

  if (refreshInterval) {
    clearInterval(refreshInterval);
    refreshInterval = null;
  }

  if (chatAbortController) {
    chatAbortController.abort();
  }
}

function showApp() {
  $("pairingView").classList.add("hidden");
  $("appView").classList.remove("hidden");

  setConnection(true, "Connected");
}

function switchView(view) {
  $("chatView").classList.toggle("hidden", view !== "chat");
  $("inboxView").classList.toggle("hidden", view !== "inbox");
  $("jobsView").classList.toggle("hidden", view !== "jobs");
  $("smartHomeView").classList.toggle("hidden", view !== "smart-home");
  $("storyStudioView").classList.toggle("hidden", view !== "story-studio");
  $("cutoutTalesView").classList.toggle("hidden", view !== "cutout-tales");

  document.querySelectorAll(".nav-button").forEach((button) => {
    button.classList.toggle("active", button.dataset.view === view);
  });
}

document.querySelectorAll(".nav-button").forEach((button) => {
  button.addEventListener("click", async () => {
    const view = button.dataset.view;
    switchView(view);
    if (view === "jobs" && !careerProfileLoaded) {
      await loadCareerProfile();
    }
    if (view === "smart-home") {
      await loadSmartHomeDevices();
    }
    if (view === "story-studio") {
      await loadStoryProjects();
    }
    if (view === "cutout-tales") {
      await cutoutOpen();
    }
  });
});



// ---------------------------------------------------------------------------
// Smart Home · local Tuya bulb controls
// ---------------------------------------------------------------------------

function hsvToRgb(h, s, v) {
  const c = v * s;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = v - c;
  let rgb;
  if (h < 60) rgb = [c, x, 0];
  else if (h < 120) rgb = [x, c, 0];
  else if (h < 180) rgb = [0, c, x];
  else if (h < 240) rgb = [0, x, c];
  else if (h < 300) rgb = [x, 0, c];
  else rgb = [c, 0, x];
  return rgb.map((value) => Math.round((value + m) * 255));
}

function drawSmartHomeColourWheel() {
  const canvas = $("smartHomeColourWheel");
  if (!canvas) return;
  const context = canvas.getContext("2d");
  const { width, height } = canvas;
  const image = context.createImageData(width, height);
  const radius = Math.min(width, height) / 2 - 2;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const dx = x + 0.5 - width / 2;
      const dy = y + 0.5 - height / 2;
      const distance = Math.sqrt(dx * dx + dy * dy);
      const offset = (y * width + x) * 4;
      if (distance <= radius) {
        const hue = (Math.atan2(dy, dx) * 180 / Math.PI + 360) % 360;
        const saturation = Math.min(1, distance / radius);
        const rgb = hsvToRgb(hue, saturation, 1);
        image.data[offset] = rgb[0];
        image.data[offset + 1] = rgb[1];
        image.data[offset + 2] = rgb[2];
        image.data[offset + 3] = 255;
      }
    }
  }
  context.putImageData(image, 0, 0);
  const angle = smartHomeHue * Math.PI / 180;
  const markerRadius = radius * smartHomeSaturation;
  const markerX = width / 2 + Math.cos(angle) * markerRadius;
  const markerY = height / 2 + Math.sin(angle) * markerRadius;
  context.beginPath();
  context.arc(markerX, markerY, 7, 0, Math.PI * 2);
  context.strokeStyle = "#ffffff";
  context.lineWidth = 3;
  context.stroke();
  context.beginPath();
  context.arc(markerX, markerY, 9, 0, Math.PI * 2);
  context.strokeStyle = "#111827";
  context.lineWidth = 1;
  context.stroke();
  updateSmartHomeColourPreview();
}

function updateSmartHomeColourPreview() {
  const rgb = hsvToRgb(smartHomeHue, smartHomeSaturation, smartHomeColourBrightness);
  const hex = `#${rgb.map((part) => part.toString(16).padStart(2, "0")).join("")}`.toUpperCase();
  $("selectedColourHex").textContent = hex;
  $("smartHomeColourPreview").style.background = hex;
  $("colourSaturationValue").textContent = `${Math.round(smartHomeSaturation * 100)}%`;
  $("colourBrightnessValue").textContent = `${Math.round(smartHomeColourBrightness * 100)}%`;
}

function selectSmartHomeWheelPoint(event) {
  const canvas = $("smartHomeColourWheel");
  const rect = canvas.getBoundingClientRect();
  const scaleX = canvas.width / rect.width;
  const scaleY = canvas.height / rect.height;
  const x = (event.clientX - rect.left) * scaleX - canvas.width / 2;
  const y = (event.clientY - rect.top) * scaleY - canvas.height / 2;
  const radius = Math.min(canvas.width, canvas.height) / 2 - 2;
  const distance = Math.min(radius, Math.sqrt(x * x + y * y));
  smartHomeHue = (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;
  smartHomeSaturation = distance / radius;
  $("colourSaturation").value = String(Math.round(smartHomeSaturation * 100));
  drawSmartHomeColourWheel();
}

function setSmartHomeMessage(message, isError = false) {
  const element = $("smartHomeMessage");
  element.textContent = message;
  element.classList.toggle("error", isError);
}

function updateSmartHomeStatus(status) {
  const dps = status?.dps || {};
  if (typeof dps["20"] === "boolean") $("smartHomePower").checked = dps["20"];
  if (Number.isFinite(Number(dps["22"]))) {
    const brightness = Math.max(10, Math.min(1000, Number(dps["22"])));
    $("whiteBrightness").value = String(brightness);
    $("whiteBrightnessValue").textContent = `${Math.round(brightness / 10)}%`;
  }
}

async function loadSmartHomeDevices() {
  try {
    const result = await api("/smart-home/devices");
    const devices = result?.devices || [];
    if (!devices.length) {
      $("smartHomeDevicePanel").classList.add("hidden");
      setSmartHomeMessage("No Smart Home device registered yet. Select Discover device to find your bulb.");
      return;
    }
    smartHomeDevice = devices[0];
    $("smartHomeDevicePanel").classList.remove("hidden");
    $("smartHomeDeviceName").textContent = smartHomeDevice.name || "Wipro Smart Bulb";
    $("smartHomeDeviceMeta").textContent = `${smartHomeDevice.is_online ? "Online" : "Last known"} · ${smartHomeDevice.ip_address || "IP unknown"}`;
    setSmartHomeMessage("Device registered. Reading its current state…");
    await refreshSmartHomeStatus();
  } catch (error) {
    setSmartHomeMessage(error.message, true);
  }
}

async function refreshSmartHomeStatus() {
  if (smartHomeStatusInFlight || smartHomeCommandInFlight || smartHomeDiscoverInFlight) return;
  if (!smartHomeDevice?.device_id) return loadSmartHomeDevices();
  smartHomeStatusInFlight = true;
  const button = $("refreshSmartHomeButton");
  const controller = new AbortController();
  smartHomeStatusAbortController = controller;
  button.disabled = true;
  try {
    const result = await api(
      `/smart-home/devices/${encodeURIComponent(smartHomeDevice.device_id)}/status`,
      { signal: controller.signal, timeoutMs: 22000 },
    );
    smartHomeDevice = result.device || smartHomeDevice;
    updateSmartHomeStatus(result.status);
    $("smartHomeDeviceMeta").textContent = `Online · ${smartHomeDevice.ip_address || "local network"}`;
    setSmartHomeMessage("Status received from the bulb.");
  } catch (error) {
    // A Discover click intentionally aborts this request; don't overwrite its UI.
    if (error.name !== "AbortError") setSmartHomeMessage(error.message, true);
  } finally {
    if (smartHomeStatusAbortController === controller) {
      smartHomeStatusAbortController = null;
      smartHomeStatusInFlight = false;
      button.disabled = false;
    }
  }
}

async function discoverSmartHomeDevice() {
  // Allow Discover to recover from a status fetch that is already hanging.
  if (smartHomeStatusAbortController) {
    smartHomeStatusAbortController.abort();
    smartHomeStatusAbortController = null;
    smartHomeStatusInFlight = false;
  }
  if (smartHomeCommandInFlight || smartHomeDiscoverInFlight) return;
  smartHomeDiscoverInFlight = true;
  const button = $("discoverSmartHomeButton");
  button.disabled = true;
  $("refreshSmartHomeButton").disabled = true;
  setSmartHomeMessage("Searching for your Wipro bulb…");
  try {
    const result = await api("/smart-home/discover", {
      method: "POST",
      timeoutMs: 25000,
    });
    smartHomeDevice = result.device;
    $("smartHomeDevicePanel").classList.remove("hidden");
    $("smartHomeDeviceName").textContent = smartHomeDevice.name || "Wipro Smart Bulb";
    $("smartHomeDeviceMeta").textContent = `Online · ${smartHomeDevice.ip_address}`;
    updateSmartHomeStatus(result.status);
    setSmartHomeMessage("Bulb discovered and authenticated.");
  } catch (error) {
    setSmartHomeMessage(error.message, true);
  } finally {
    smartHomeDiscoverInFlight = false;
    button.disabled = false;
    $("refreshSmartHomeButton").disabled = false;
  }
}

async function sendSmartHomeCommand(command, value) {
  if (smartHomeStatusInFlight || smartHomeCommandInFlight || smartHomeDiscoverInFlight) return;
  if (!smartHomeDevice?.device_id) {
    setSmartHomeMessage("Discover the bulb before sending commands.", true);
    return;
  }
  smartHomeCommandInFlight = true;
  const controls = [
    "smartHomePower",
    "whiteBrightness",
    "applyWhiteBrightnessButton",
    "applyColourButton",
    "refreshSmartHomeButton",
    "discoverSmartHomeButton",
  ];
  controls.forEach((id) => { $(id).disabled = true; });
  setSmartHomeMessage(`Sending ${command} command…`);
  try {
    const result = await api(`/smart-home/devices/${encodeURIComponent(smartHomeDevice.device_id)}/commands`, {
      method: "POST",
      body: JSON.stringify({ command, value }),
      timeoutMs: 25000,
    });
    if (result.device_status) {
      updateSmartHomeStatus(result.device_status);
      setSmartHomeMessage(`${command[0].toUpperCase()}${command.slice(1)} command sent. Authenticated status was read back.`);
    } else {
      setSmartHomeMessage(`${command[0].toUpperCase()}${command.slice(1)} command sent, but the bulb did not provide a status readback${result.readback_error ? `: ${result.readback_error}` : "."}`);
    }
  } catch (error) {
    setSmartHomeMessage(error.message, true);
  } finally {
    smartHomeCommandInFlight = false;
    controls.forEach((id) => { $(id).disabled = false; });
  }
}

$("discoverSmartHomeButton").addEventListener("click", discoverSmartHomeDevice);
$("refreshSmartHomeButton").addEventListener("click", refreshSmartHomeStatus);
$("smartHomePower").addEventListener("change", (event) => {
  sendSmartHomeCommand("power", event.target.checked);
});
$("whiteBrightness").addEventListener("input", (event) => {
  $("whiteBrightnessValue").textContent = `${Math.round(Number(event.target.value) / 10)}%`;
});
$("applyWhiteBrightnessButton").addEventListener("click", () => {
  sendSmartHomeCommand("brightness", Number($("whiteBrightness").value));
});
$("colourSaturation").addEventListener("input", (event) => {
  smartHomeSaturation = Number(event.target.value) / 100;
  drawSmartHomeColourWheel();
});
$("colourBrightness").addEventListener("input", (event) => {
  smartHomeColourBrightness = Number(event.target.value) / 100;
  updateSmartHomeColourPreview();
});
$("smartHomeColourWheel").addEventListener("pointerdown", (event) => {
  $("smartHomeColourWheel").setPointerCapture(event.pointerId);
  selectSmartHomeWheelPoint(event);
});
$("smartHomeColourWheel").addEventListener("pointermove", (event) => {
  if (event.buttons === 1) selectSmartHomeWheelPoint(event);
});
$("applyColourButton").addEventListener("click", () => {
  const hue = Math.round(smartHomeHue);
  const saturation = Math.round(smartHomeSaturation * 1000);
  const value = Math.round(smartHomeColourBrightness * 1000);
  const toHex4 = (number) => number.toString(16).padStart(4, "0");
  sendSmartHomeCommand("color", `${toHex4(hue)}${toHex4(saturation)}${toHex4(value)}`);
});
drawSmartHomeColourWheel();

// ---------------------------------------------------------------------------
// Career profile / Job Assistant
// ---------------------------------------------------------------------------

const PROFILE_LIST_CONFIG = {
  education: {
    container: "educationEntries",
    key: "education",
    title: "Education",
    required: ["institution"],
    fields: [
      ["institution", "Institution", "text", true],
      ["degree", "Degree", "text"],
      ["field_of_study", "Field of study", "text"],
      ["location", "Location", "text"],
      ["start_date", "Start date", "date"],
      ["end_date", "End date", "date"],
      ["grade", "Grade / GPA", "text"],
      ["description", "Details", "textarea"],
    ],
  },
  work_experience: {
    container: "experienceEntries",
    key: "work_experience",
    title: "Work experience",
    required: ["company", "title"],
    fields: [
      ["company", "Company", "text", true],
      ["title", "Job title", "text", true],
      ["location", "Location", "text"],
      ["employment_type", "Employment type", "text"],
      ["start_date", "Start date", "date"],
      ["end_date", "End date", "date"],
      ["summary", "Responsibilities / context", "textarea"],
      ["achievements", "Achievements (one per line)", "listarea"],
      ["technologies", "Technologies (one per line)", "listarea"],
    ],
    current: true,
  },
  internships: {
    container: "internshipEntries",
    key: "internships",
    title: "Internship",
    required: ["company", "title"],
    fields: [
      ["company", "Organization", "text", true],
      ["title", "Internship role", "text", true],
      ["location", "Location", "text"],
      ["employment_type", "Type", "text"],
      ["start_date", "Start date", "date"],
      ["end_date", "End date", "date"],
      ["summary", "Responsibilities / context", "textarea"],
      ["achievements", "Achievements (one per line)", "listarea"],
      ["technologies", "Technologies (one per line)", "listarea"],
    ],
    current: true,
  },
  projects: {
    container: "projectEntries",
    key: "projects",
    title: "Project",
    required: ["name"],
    fields: [
      ["name", "Project name", "text", true],
      ["role", "Your role", "text"],
      ["url", "Project URL", "url"],
      ["description", "Description", "textarea"],
      ["technologies", "Technologies (one per line)", "listarea"],
      ["outcomes", "Outcomes (one per line)", "listarea"],
    ],
  },
  certifications: {
    container: "certificationEntries",
    key: "certifications",
    title: "Certification",
    required: ["name"],
    fields: [
      ["name", "Certification name", "text", true],
      ["issuer", "Issuer", "text"],
      ["issue_date", "Issue date", "date"],
      ["expiry_date", "Expiry date", "date"],
      ["credential_id", "Credential ID", "text"],
      ["credential_url", "Credential URL", "url"],
    ],
  },
};

function escapeProfileHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function valueForInput(value) {
  if (value == null) return "";
  if (Array.isArray(value)) return value.join("\n");
  return String(value);
}

function renderProfileField(field, item = {}) {
  const [name, label, type, required] = field;
  const value = item[name];
  const escaped = escapeProfileHtml(valueForInput(value));
  const requiredAttr = required ? " required" : "";
  const inputType = type === "date" || type === "url" ? type : "text";
  const control = type === "textarea" || type === "listarea"
    ? `<textarea data-field="${name}" rows="${type === "listarea" ? 2 : 3}" placeholder="${escapeProfileHtml(label)}">${escaped}</textarea>`
    : `<input data-field="${name}" type="${inputType}" value="${escaped}"${requiredAttr}>`;
  return `<div class="profile-field"><label>${escapeProfileHtml(label)}</label>${control}</div>`;
}

function renderProfileEntry(section, item = {}, index = 0) {
  const config = PROFILE_LIST_CONFIG[section];
  const fields = config.fields.map((field) => renderProfileField(field, item)).join("");
  const current = config.current
    ? `<label class="profile-current-check"><input data-field="is_current" type="checkbox" ${item.is_current ? "checked" : ""}> Currently in this role</label>`
    : "";
  return `<article class="profile-entry" data-profile-entry="${section}">
    <div class="profile-entry-heading"><strong>${escapeProfileHtml(config.title)} ${index + 1}</strong><button type="button" class="text-button remove-entry-button" data-remove-entry>Remove</button></div>
    <div class="profile-fields profile-fields-2">${fields}</div>${current}
  </article>`;
}

function renderProfileEntries(section, entries = []) {
  const config = PROFILE_LIST_CONFIG[section];
  const container = $(config.container);
  container.replaceChildren();
  if (!entries.length) {
    const empty = document.createElement("div");
    empty.className = "profile-list-empty";
    empty.textContent = `No ${config.title.toLowerCase()} added yet.`;
    container.append(empty);
    return;
  }
  container.innerHTML = entries.map((item, index) => renderProfileEntry(section, item, index)).join("");
}

function splitProfileList(value, commaSeparated = false) {
  const pattern = commaSeparated ? /[\n,]+/ : /\r?\n/;
  return String(value || "").split(pattern).map((item) => item.trim()).filter(Boolean);
}

function setProfileInput(id, value) {
  const element = $(id);
  if (element) element.value = value == null ? "" : String(value);
}

function populateCareerProfile(profile = {}) {
  careerProfileData = profile;
  const personal = profile.personal || {};
  setProfileInput("careerFullName", personal.full_name);
  setProfileInput("careerEmail", personal.email);
  setProfileInput("careerPhone", personal.phone);
  setProfileInput("careerLocation", personal.current_location);
  setProfileInput("careerLinkedin", personal.linkedin_url);
  setProfileInput("careerGithub", personal.github_url);
  setProfileInput("careerPortfolio", personal.portfolio_url);
  setProfileInput("careerHeadline", profile.professional_headline);
  setProfileInput("careerSummary", profile.professional_summary);
  setProfileInput("careerSkills", valueForInput(profile.skills));
  setProfileInput("careerLanguages", valueForInput(profile.languages));

  const preferences = profile.preferences || {};
  setProfileInput("preferredTitles", valueForInput(preferences.preferred_titles));
  setProfileInput("preferredIndustries", valueForInput(preferences.industries));
  setProfileInput("preferredLocations", valueForInput(preferences.preferred_locations));
  setProfileInput("workArrangements", valueForInput(preferences.work_arrangements));
  setProfileInput("excludedCompanies", valueForInput(preferences.excluded_companies));
  setProfileInput("experienceLevel", preferences.experience_level);
  setProfileInput("minimumSalary", preferences.minimum_salary);
  setProfileInput("targetSalary", preferences.target_salary);
  setProfileInput("salaryCurrency", preferences.salary_currency || "INR");

  renderProfileEntries("education", profile.education || []);
  renderProfileEntries("work_experience", profile.work_experience || []);
  renderProfileEntries("internships", profile.internships || []);
  renderProfileEntries("projects", profile.projects || []);
  renderProfileEntries("certifications", profile.certifications || []);
  setProfileInput("masterResumeText", profile.master_resume_text);
  $("masterResumeFileLabel").textContent = profile.master_resume_filename || "No resume imported";
  $("resumeImportStatus").textContent = profile.master_resume_uploaded_at
    ? `Imported ${new Date(profile.master_resume_uploaded_at).toLocaleString()}. Extracted text is stored in your profile history.`
    : "Only the extracted text is saved in your career profile revision history.";
  updateProfileCompleteness(profile);
}

function readRepeatedProfileEntries(section) {
  const config = PROFILE_LIST_CONFIG[section];
  const rows = [...$(config.container).querySelectorAll("[data-profile-entry]")];
  const output = [];
  for (const row of rows) {
    const item = {};
    let hasAnyValue = false;
    for (const [name, , type] of config.fields) {
      const control = row.querySelector(`[data-field="${name}"]`);
      let value = control?.value?.trim() ?? "";
      if (type === "listarea") value = splitProfileList(value, false);
      else if (value === "") value = null;
      if (Array.isArray(value) ? value.length > 0 : value !== null) hasAnyValue = true;
      item[name] = value;
    }
    if (config.current) {
      item.is_current = Boolean(row.querySelector('[data-field="is_current"]')?.checked);
      if (item.is_current) hasAnyValue = true;
      if (item.is_current) item.end_date = null;
    }
    if (!hasAnyValue) continue;
    for (const required of config.required) {
      if (!item[required]) {
        throw new Error(`${config.title} entry is missing ${required.replaceAll("_", " ")}.`);
      }
    }
    output.push(item);
  }
  return output;
}

function collectCareerProfile() {
  const optional = (id) => $(id).value.trim() || null;
  const integerOrNull = (id) => {
    const value = $(id).value.trim();
    if (!value) return null;
    const parsed = Number(value);
    if (!Number.isSafeInteger(parsed) || parsed < 0) throw new Error(`${id} must be a non-negative whole number.`);
    return parsed;
  };
  const masterResumeText = optional("masterResumeText");
  const salaryCurrency = ($( "salaryCurrency").value.trim() || "INR").toUpperCase();
  if (salaryCurrency.length !== 3) throw new Error("Salary currency must be a three-letter code such as INR or USD.");
  const profile = {
    personal: {
      full_name: optional("careerFullName"),
      email: optional("careerEmail"),
      phone: optional("careerPhone"),
      current_location: optional("careerLocation"),
      linkedin_url: optional("careerLinkedin"),
      github_url: optional("careerGithub"),
      portfolio_url: optional("careerPortfolio"),
    },
    professional_headline: optional("careerHeadline"),
    professional_summary: optional("careerSummary"),
    // Not editable in this form yet; carried through so a save never drops approved variants.
    summary_variants: careerProfileData?.summary_variants || [],
    headline_variants: careerProfileData?.headline_variants || [],
    skill_groups: careerProfileData?.skill_groups || [],
    skills: splitProfileList($("careerSkills").value, true),
    languages: splitProfileList($("careerLanguages").value, true),
    education: readRepeatedProfileEntries("education"),
    work_experience: readRepeatedProfileEntries("work_experience"),
    internships: readRepeatedProfileEntries("internships"),
    projects: readRepeatedProfileEntries("projects"),
    certifications: readRepeatedProfileEntries("certifications"),
    preferences: {
      preferred_titles: splitProfileList($("preferredTitles").value, true),
      industries: splitProfileList($("preferredIndustries").value, true),
      preferred_locations: splitProfileList($("preferredLocations").value, true),
      work_arrangements: splitProfileList($("workArrangements").value, true),
      excluded_companies: splitProfileList($("excludedCompanies").value, true),
      experience_level: optional("experienceLevel"),
      minimum_salary: integerOrNull("minimumSalary"),
      target_salary: integerOrNull("targetSalary"),
      salary_currency: salaryCurrency,
    },
    master_resume_text: masterResumeText,
    master_resume_filename: masterResumeText ? (careerProfileData?.master_resume_filename || null) : null,
    master_resume_uploaded_at: masterResumeText ? (careerProfileData?.master_resume_uploaded_at || null) : null,
  };
  return profile;
}

function updateProfileCompleteness(profile) {
  const checks = [
    Boolean(profile.personal?.full_name), Boolean(profile.personal?.email),
    Boolean(profile.professional_headline || profile.professional_summary),
    (profile.skills || []).length > 0, (profile.education || []).length > 0,
    (profile.work_experience || []).length + (profile.internships || []).length > 0,
    (profile.projects || []).length > 0, (profile.certifications || []).length > 0,
    (profile.preferences?.preferred_titles || []).length > 0,
    Boolean(profile.master_resume_text),
  ];
  const percent = Math.round(checks.filter(Boolean).length / checks.length * 100);
  $("profileCompletenessBar").style.width = `${percent}%`;
  $("profileCompletenessText").textContent = `${percent}% complete`;
}

function updateProfileRevisionLabel(revision, updatedAt) {
  careerProfileRevision = revision || 0;
  $("careerProfileRevision").textContent = careerProfileRevision
    ? `Revision ${careerProfileRevision}${updatedAt ? ` · ${new Date(updatedAt).toLocaleDateString()}` : ""}`
    : "Not saved yet";
}

async function loadCareerProfile() {
  $("profileSaveStatus").textContent = "Loading…";
  try {
    const result = await api("/jobs/profile");
    populateCareerProfile(result.profile || {});
    updateProfileRevisionLabel(result.revision, result.updated_at);
    careerProfileLoaded = true;
    $("profileSaveStatus").textContent = "";
    await loadCareerProfileHistory();
    await loadResumeVersions();
  } catch (error) {
    $("profileSaveStatus").textContent = error.message;
  }
}

async function loadCareerProfileHistory() {
  const container = $("careerProfileHistory");
  try {
    const revisions = await api("/jobs/profile/revisions?limit=20");
    container.replaceChildren();
    if (!revisions.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No saved revisions yet.";
      container.append(empty);
      return;
    }
    for (const revision of revisions) {
      const row = document.createElement("div");
      row.className = "profile-history-row";
      const info = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = `Revision ${revision.revision}`;
      const note = document.createElement("span");
      note.textContent = revision.change_note || "Profile update";
      const date = document.createElement("small");
      date.textContent = new Date(revision.created_at).toLocaleString();
      info.append(title, note, date);
      const view = document.createElement("button");
      view.type = "button";
      view.className = "text-button";
      view.textContent = "View";
      view.dataset.profileRevision = String(revision.revision);
      row.append(info, view);
      container.append(row);
    }
  } catch (error) {
    container.textContent = error.message;
  }
}

async function showCareerProfileRevision(revisionNumber) {
  const preview = $("profileRevisionPreview");
  try {
    const result = await api(`/jobs/profile/revisions/${revisionNumber}`);
    preview.textContent = JSON.stringify({
      revision: result.revision,
      created_at: result.created_at,
      change_note: result.change_note,
      profile: result.profile,
    }, null, 2);
    preview.classList.remove("hidden");
  } catch (error) {
    toast(`Could not load revision: ${error.message}`);
  }
}

$("careerProfileForm").addEventListener("input", (event) => {
  if (event.target?.id === "masterResumeUpload") return;
  careerProfileDirty = true;
  $("profileSaveStatus").textContent = "Unsaved changes";
});

$("careerProfileForm").addEventListener("change", (event) => {
  if (event.target?.id === "masterResumeUpload") return;
  careerProfileDirty = true;
  $("profileSaveStatus").textContent = "Unsaved changes";
});

$("careerProfileForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = $("saveCareerProfileButton");
  button.disabled = true;
  $("profileSaveStatus").textContent = "Saving…";
  try {
    const profile = collectCareerProfile();
    if (profile.preferences.target_salary !== null && profile.preferences.minimum_salary !== null && profile.preferences.target_salary < profile.preferences.minimum_salary) {
      throw new Error("Target salary cannot be lower than minimum salary.");
    }
    const result = await api("/jobs/profile", {
      method: "PUT",
      body: JSON.stringify({ profile, change_note: $("profileChangeNote").value.trim() || null }),
    });
    populateCareerProfile(result.profile);
    updateProfileRevisionLabel(result.revision, result.updated_at);
    $("profileChangeNote").value = "";
    careerProfileDirty = false;
    careerProfileLoaded = true;
    $("profileSaveStatus").textContent = "Saved";
    toast(`Career profile saved as revision ${result.revision}.`);
    await loadCareerProfileHistory();
  } catch (error) {
    $("profileSaveStatus").textContent = error.message;
    toast(`Profile not saved: ${error.message}`);
  } finally {
    button.disabled = false;
  }
});

$("jobsView").addEventListener("click", async (event) => {
  const addButton = event.target.closest("[data-add-list]");
  if (addButton) {
    careerProfileDirty = true;
    $("profileSaveStatus").textContent = "Unsaved changes";
    const section = addButton.dataset.addList;
    const config = PROFILE_LIST_CONFIG[section];
    if (!config) return;
    const container = $(config.container);
    container.querySelector(".profile-list-empty")?.remove();
    const rows = container.querySelectorAll("[data-profile-entry]");
    const wrapper = document.createElement("div");
    wrapper.innerHTML = renderProfileEntry(section, {}, rows.length);
    container.append(wrapper.firstElementChild);
    wrapper.remove();
    return;
  }

  const removeButton = event.target.closest("[data-remove-entry]");
  if (removeButton) {
    careerProfileDirty = true;
    $("profileSaveStatus").textContent = "Unsaved changes";
    const entry = removeButton.closest("[data-profile-entry]");
    const section = entry?.dataset.profileEntry;
    entry?.remove();
    if (section) {
      const config = PROFILE_LIST_CONFIG[section];
      const container = $(config.container);
      const remaining = container.querySelectorAll("[data-profile-entry]").length;
      if (!remaining) {
        const empty = document.createElement("div");
        empty.className = "profile-list-empty";
        empty.textContent = `No ${config.title.toLowerCase()} added yet.`;
        container.append(empty);
      } else {
        [...container.querySelectorAll("[data-profile-entry]")].forEach((row, index) => {
          const title = row.querySelector(".profile-entry-heading strong");
          if (title) title.textContent = `${config.title} ${index + 1}`;
        });
      }
    }
    return;
  }

  const revisionButton = event.target.closest("[data-profile-revision]");
  if (revisionButton) await showCareerProfileRevision(revisionButton.dataset.profileRevision);
});

$("refreshProfileHistoryButton").addEventListener("click", loadCareerProfileHistory);

async function uploadMasterResumeVersion() {
  if (careerProfileDirty) {
    toast("Save your structured profile changes before uploading a new master resume version.");
    return;
  }
  const file = $("masterResumeUpload").files?.[0];
  if (!file) {
    toast("Choose a PDF, TXT or Markdown source resume first.");
    return;
  }
  if (file.size > 8 * 1024 * 1024) {
    toast("Resume uploads are limited to 8 MB.");
    return;
  }
  const button = $("uploadMasterResumeButton");
  button.disabled = true;
  $("resumeImportStatus").textContent = "Extracting text and storing a private immutable version…";
  try {
    const response = await fetch(`${API}/jobs/resume-manager/versions?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": file.type || "application/octet-stream" },
      body: file,
    });
    const responseText = await response.text();
    let result;
    try { result = responseText ? JSON.parse(responseText) : null; } catch { result = { detail: responseText }; }
    if (response.status === 401) {
      showPairing();
      throw new Error("Your session has expired. Please pair again.");
    }
    if (!response.ok) throw new Error(result?.detail || `Upload failed (${response.status})`);
    $("resumeImportStatus").textContent = `Stored immutable resume version ${result.version_number}: ${result.filename}. Review the imported text and structured profile fields.`;
    $("masterResumeUpload").value = "";
    await loadCareerProfile();
    await loadResumeVersions();
    toast(`Master resume saved as version ${result.version_number}.`);
  } catch (error) {
    $("resumeImportStatus").textContent = error.message;
    toast(`Resume version upload failed: ${error.message}`);
  } finally {
    button.disabled = false;
  }
}

$("uploadMasterResumeButton").addEventListener("click", uploadMasterResumeVersion);

// ---------------------------------------------------------------------------
// Resume Manager · immutable versions, sequential batches and reviewed SMTP
// ---------------------------------------------------------------------------

function resumeBatchIsActive(batch) {
  return Boolean(batch && ["queued", "processing"].includes(batch.status));
}

async function loadResumeVersions() {
  const container = $("resumeVersionHistory");
  if (!container) return;
  try {
    const result = await api("/jobs/resume-manager/versions");
    const versions = result.items || [];
    container.replaceChildren();
    if (!versions.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No immutable source versions yet. Upload your master resume above.";
      container.append(empty);
      return;
    }
    for (const version of versions) {
      const row = document.createElement("div");
      row.className = "resume-version-row";
      const info = document.createElement("div");
      const heading = document.createElement("strong");
      heading.textContent = `Version ${version.version_number} · ${version.filename}`;
      const meta = document.createElement("span");
      meta.textContent = `${version.is_active ? "Active source" : "Historical version"} · Profile revision ${version.uploaded_profile_revision} · ${version.created_at ? new Date(version.created_at).toLocaleString() : "Unknown date"}`;
      const hash = document.createElement("small");
      hash.textContent = `SHA-256 ${version.sha256}`;
      info.append(heading, meta, hash);
      row.append(info);
      const download = document.createElement("a");
      download.href = `${API}/jobs/resume-manager/versions/${version.id}/download`;
      download.textContent = "Download source";
      download.rel = "noopener noreferrer";
      row.append(download);
      if (!version.is_active) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "secondary-button compact-button";
        button.textContent = "Activate this version";
        button.dataset.activateResumeVersion = version.id;
        row.append(button);
      } else {
        const active = document.createElement("span");
        active.className = "job-status-chip discovery-known";
        active.textContent = "Active";
        row.append(active);
      }
      container.append(row);
    }
  } catch (error) {
    container.textContent = `Could not load resume versions: ${error.message}`;
  }
}

async function handleResumeVersionAction(event) {
  const button = event.target.closest("[data-activate-resume-version]");
  if (!button) return;
  if (!window.confirm("Restore this historical resume and the structured career-profile snapshot captured with it? A new immutable profile revision will be created.")) return;
  button.disabled = true;
  try {
    const result = await api(`/jobs/resume-manager/versions/${button.dataset.activateResumeVersion}/activate`, { method: "POST" });
    await loadCareerProfile();
    await loadResumeVersions();
    toast(`Resume version ${result.version_number} activated as a new profile revision.`);
  } catch (error) {
    toast(`Could not activate resume version: ${error.message}`);
    button.disabled = false;
  }
}

function appendResumeExternalLink(parent, urlValue, label) {
  const url = safeExternalUrl(urlValue);
  if (!url) return;
  const link = document.createElement("a");
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.textContent = label;
  parent.append(link);
}

function renderResumeManagerBatch(batch) {
  const status = $("resumeManagerRunStatus");
  const bar = $("resumeManagerProgressBar");
  const container = $("resumeManagerItems");
  const startButton = $("runResumeManagerButton");
  const cancelButton = $("cancelResumeBatchButton");
  if (!batch) {
    status.textContent = "No Resume Manager batch yet.";
    bar.style.width = "0%";
    container.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "Upload a master resume, complete your structured profile and start a batch.";
    container.append(empty);
    startButton.disabled = false;
    cancelButton.classList.add("hidden");
    return;
  }
  const items = batch.items || [];
  const cancelled = items.filter((item) => item.status === "cancelled").length;
  const done = Number(batch.ready_count || 0) + Number(batch.failed_count || 0) + cancelled;
  const percent = batch.total_count ? Math.min(100, Math.round(done / batch.total_count * 100)) : 0;
  bar.style.width = `${percent}%`;
  const triggerLabel = batch.trigger === "discovery" ? "Auto · discovery report" : "Manual";
  status.textContent = `${triggerLabel} · ${batch.status.toUpperCase()} · ${done}/${batch.total_count} jobs processed · ${batch.ready_count} resumes ready · ${batch.failed_count} failed · Pinned profile revision ${batch.profile_revision}`;
  startButton.disabled = resumeBatchIsActive(batch);
  cancelButton.classList.toggle("hidden", !resumeBatchIsActive(batch));
  cancelButton.dataset.resumeRunId = batch.id;
  container.replaceChildren();
  if (!items.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No job items were recorded in this batch.";
    container.append(empty);
    return;
  }
  for (const item of items) {
    const card = document.createElement("article");
    card.className = "resume-manager-item";
    card.dataset.resumeItem = item.id;

    const header = document.createElement("div");
    header.className = "resume-manager-item-header";
    const titleWrap = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = item.title || "Untitled role";
    const company = document.createElement("p");
    company.className = "muted small";
    company.textContent = item.company || "Company not identified";
    titleWrap.append(title, company);
    const pill = document.createElement("span");
    pill.className = `job-status-chip ${item.status === "failed" ? "freshness-stale" : item.status === "ready" ? "discovery-known" : "discovery-new"}`;
    pill.textContent = `${item.status} · ${item.stage}`;
    header.append(titleWrap, pill);
    card.append(header);

    const message = document.createElement("p");
    message.className = "muted small resume-manager-progress-message";
    message.textContent = `${item.progress_message || "Waiting in queue"}${Number.isInteger(item.match_score) ? ` · ${item.match_score}% match` : ""}`;
    card.append(message);

    const jobLinks = document.createElement("div");
    jobLinks.className = "resume-manager-links";
    appendResumeExternalLink(jobLinks, item.job_url, "Original job listing ↗");
    if (item.application_url !== item.job_url) appendResumeExternalLink(jobLinks, item.application_url, "Application page ↗");
    card.append(jobLinks);

    const research = item.research || {};
    const researchDetails = document.createElement("details");
    researchDetails.className = "resume-research-details";
    const researchSummary = document.createElement("summary");
    const sourceCount = (research.sources || []).length;
    const resumeReferences = Number(research.public_resume_reference_count || 0);
    researchSummary.textContent = `Company / role research · ${research.status || "pending"} · ${sourceCount} source(s) · ${resumeReferences} public CV/resume reference(s)`;
    researchDetails.append(researchSummary);
    if (research.queries?.length) {
      const querySummary = document.createElement("small");
      querySummary.className = "muted tiny";
      querySummary.textContent = `Research queries: ${research.queries.join(" · ")}`;
      researchDetails.append(querySummary);
    }
    if (research.public_resume_note) {
      const note = document.createElement("p");
      note.className = "muted tiny resume-research-warning";
      note.textContent = research.public_resume_note;
      researchDetails.append(note);
    }
    for (const source of research.sources || []) {
      const sourceRow = document.createElement("div");
      sourceRow.className = "resume-research-source";
      const kind = document.createElement("strong");
      kind.textContent = source.kind === "public_resume_reference_unverified"
        ? "Public résumé/CV reference · unverified"
        : source.kind === "company_or_hiring_context" ? "Company / hiring context" : "Role / industry context";
      const sourceTitle = document.createElement("span");
      sourceTitle.textContent = source.title || "Search result";
      sourceRow.append(kind, sourceTitle);
      appendResumeExternalLink(sourceRow, source.url, "Open source ↗");
      if (source.snippet) {
        const snippet = document.createElement("small");
        snippet.textContent = source.snippet;
        sourceRow.append(snippet);
      }
      researchDetails.append(sourceRow);
    }
    if (research.errors?.length) {
      const errors = document.createElement("small");
      errors.textContent = `Research warnings: ${research.errors.join(" · ")}`;
      researchDetails.append(errors);
    }
    card.append(researchDetails);

    if (item.tailored_resume_id) {
      const downloads = document.createElement("div");
      downloads.className = "resume-manager-downloads";
      const pdf = document.createElement("a");
      pdf.href = `${API}/jobs/resume-manager/resumes/${item.tailored_resume_id}/download?format=pdf`;
      pdf.target = "_blank";
      pdf.rel = "noopener noreferrer";
      pdf.textContent = "Download one-page PDF ↗";
      const tex = document.createElement("a");
      tex.href = `${API}/jobs/resume-manager/resumes/${item.tailored_resume_id}/download?format=tex`;
      tex.target = "_blank";
      tex.rel = "noopener noreferrer";
      tex.textContent = "View LaTeX source ↗";
      downloads.append(pdf);
      if (item.has_docx) {
        const docx = document.createElement("a");
        docx.href = `${API}/jobs/resume-manager/resumes/${item.tailored_resume_id}/download?format=docx`;
        docx.target = "_blank";
        docx.rel = "noopener noreferrer";
        docx.textContent = "Download DOCX ↗";
        downloads.append(docx);
      }
      downloads.append(tex);
      card.append(downloads);
      if (item.keyword_coverage && item.keyword_coverage.pct != null) {
        card.append(buildCoverageBlock(item.keyword_coverage));
      }
      if (item.ats_validation) {
        const validation = document.createElement("small");
        validation.className = "muted tiny";
        validation.textContent = `A4 · ${item.page_count || item.ats_validation.page_count} page · ${item.ats_validation.font_size} · selectable text checked · ${item.ats_validation.omitted_evidence_count || 0} lower-priority fact(s) omitted to preserve one page. ATS compatibility is not guaranteed across vendors.`;
        card.append(validation);
        if ((item.ats_validation.omitted_evidence_preview || []).length) {
          const omitted = document.createElement("details");
          const summary = document.createElement("summary");
          summary.textContent = "Content omitted for the one-page limit";
          const list = document.createElement("ul");
          for (const line of item.ats_validation.omitted_evidence_preview) {
            const li = document.createElement("li");
            li.textContent = line;
            list.append(li);
          }
          omitted.append(summary, list);
          card.append(omitted);
        }
      }
    }

    if (item.error) {
      const error = document.createElement("p");
      error.className = "resume-manager-error";
      error.textContent = item.error;
      card.append(error);
    }

    container.append(card);
  }
}

let resumeBatchPollCurrentId = null;
function stopResumeBatchPolling() {
  if (resumeBatchPollTimer) clearInterval(resumeBatchPollTimer);
  resumeBatchPollTimer = null;
  resumeBatchPollCurrentId = null;
}

function watchResumeBatch(runId) {
  if (resumeBatchPollCurrentId === runId && resumeBatchPollTimer) return;
  stopResumeBatchPolling();
  resumeBatchPollCurrentId = runId;
  resumeBatchPollTimer = setInterval(async () => {
    if (resumeBatchPollInFlight) return;
    resumeBatchPollInFlight = true;
    try {
      const result = await api(`/jobs/resume-manager/runs/${runId}`);
      renderResumeManagerBatch(result);
      if (!resumeBatchIsActive(result)) stopResumeBatchPolling();
    } catch (error) {
      $("resumeManagerRunStatus").textContent = `Could not refresh Resume Manager status: ${error.message}`;
    } finally {
      resumeBatchPollInFlight = false;
    }
  }, 2500);
}

async function loadLatestResumeBatch() {
  try {
    const result = await api("/jobs/resume-manager/runs/latest");
    renderResumeManagerBatch(result);
    if (resumeBatchIsActive(result)) watchResumeBatch(result.id);
    else stopResumeBatchPolling();
  } catch (error) {
    $("resumeManagerRunStatus").textContent = `Could not load Resume Manager: ${error.message}`;
  }
}

async function startResumeManagerBatch() {
  const button = $("runResumeManagerButton");
  if (button.disabled) return;
  if (careerProfileDirty) {
    toast("Save your career profile before re-evaluating jobs; the batch pins the current saved revision.");
    switchJobsPanel("profile");
    return;
  }
  button.disabled = true;
  $("resumeManagerRunStatus").textContent = "Creating a durable batch from all active job openings…";
  try {
    const result = await api("/jobs/resume-manager/runs", { method: "POST" });
    const batch = await api(`/jobs/resume-manager/runs/${result.id}`);
    renderResumeManagerBatch(batch);
    watchResumeBatch(result.id);
    toast(`Resume Manager queued ${result.total_count} active job(s).`);
  } catch (error) {
    $("resumeManagerRunStatus").textContent = error.message;
    toast(`Could not start Resume Manager: ${error.message}`);
    button.disabled = false;
  }
}

async function cancelResumeManagerBatch() {
  const runId = $("cancelResumeBatchButton").dataset.resumeRunId;
  if (!runId || !window.confirm("Cancel the remaining jobs in this Resume Manager batch? The current stage may finish before cancellation takes effect.")) return;
  try {
    const result = await api(`/jobs/resume-manager/runs/${runId}/cancel`, { method: "POST" });
    renderResumeManagerBatch(result);
    if (!resumeBatchIsActive(result)) stopResumeBatchPolling();
  } catch (error) {
    toast(`Could not cancel batch: ${error.message}`);
  }
}

// ---------------------------------------------------------------------------
// Job discovery and matching
// ---------------------------------------------------------------------------

function switchJobsPanel(panel) {
  const showProfile = panel !== "openings";
  $("careerProfilePanel").classList.toggle("hidden", !showProfile);
  $("jobOpeningsPanel").classList.toggle("hidden", showProfile);
  $("careerProfileTab").classList.toggle("active", showProfile);
  $("jobOpeningsTab").classList.toggle("active", !showProfile);
  $("careerProfileTab").setAttribute("aria-selected", String(showProfile));
  $("jobOpeningsTab").setAttribute("aria-selected", String(!showProfile));
  if (!showProfile && !jobOpeningsLoaded) loadJobOpeningsPage();
}

function safeExternalUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

function buildCoverageBlock(coverage) {
  const wrap = document.createElement("div");
  wrap.className = "coverage-block";
  const pct = Number(coverage.pct);
  if (Number.isFinite(pct)) {
    const label = document.createElement("div");
    label.className = "coverage-label";
    const value = Math.max(0, Math.min(100, Math.round(pct)));
    label.textContent = `Keyword coverage ${value}%`;
    const track = document.createElement("div");
    track.className = "coverage-track";
    track.setAttribute("role", "img");
    track.setAttribute("aria-label", `Keyword coverage ${value} percent`);
    const fill = document.createElement("div");
    fill.className = "coverage-fill";
    fill.style.width = `${value}%`;
    track.append(fill);
    wrap.append(label, track);
  }
  const groups = [
    ["covered", "Covered", "chip-ok"],
    ["missing_backed", "In your profile, not in this resume", "chip-warn"],
    ["missing_unbacked", "Not in your profile", "chip-gap"],
  ];
  for (const [key, title, cls] of groups) {
    const values = (coverage[key] || []).slice(0, 12);
    if (!values.length) continue;
    const row = document.createElement("div");
    row.className = "chip-row";
    const heading = document.createElement("span");
    heading.className = "chip-row-title";
    heading.textContent = title;
    row.append(heading);
    for (const value of values) {
      const chip = document.createElement("span");
      chip.className = `chip ${cls}`;
      chip.textContent = value;
      row.append(chip);
    }
    wrap.append(row);
  }
  return wrap;
}

function buildTailoredResumeRow(tailored) {
  const details = document.createElement("div");
  details.className = "job-resume-block";
  const row = document.createElement("div");
  row.className = "job-resume-row";
  const badge = document.createElement("span");
  badge.className = "resume-badge";
  badge.textContent = "Tailored resume ready";
  row.append(badge);
  const links = [["pdf", "PDF"], ["docx", "DOCX"]];
  for (const [format, label] of links) {
    if (format === "docx" && !tailored.has_docx) continue;
    const link = document.createElement("a");
    link.className = "secondary-button compact-button";
    link.href = `${API}/jobs/resume-manager/resumes/${tailored.id}/download?format=${format}`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = `Download ${label}`;
    row.append(link);
  }
  details.append(row);
  details.append(buildCoverageBlock({
    pct: tailored.coverage_pct,
    covered: tailored.covered,
    missing_backed: tailored.missing_backed,
    missing_unbacked: tailored.missing_unbacked,
  }));
  return details;
}

function renderJobOpenings(items) {
  const container = $("jobOpeningsList");
  container.replaceChildren();
  if (!items.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No saved openings match these filters. Run discovery or adjust your filters.";
    container.append(empty);
    return;
  }

  for (const job of items) {
    const card = document.createElement("article");
    card.className = "job-opening-card";

    const header = document.createElement("div");
    header.className = "job-opening-header";
    const headingWrap = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = job.title || "Untitled vacancy";
    const company = document.createElement("p");
    company.className = "job-opening-company";
    company.textContent = [job.company, job.location].filter(Boolean).join(" · ") || job.source_domain;
    headingWrap.append(title, company);

    const score = document.createElement("span");
    const scoreValue = job.match?.score;
    score.className = `job-match-score ${job.match?.category || "unscored"}`;
    score.textContent = Number.isInteger(scoreValue) ? `${scoreValue}% match` : "Not scored";
    header.append(headingWrap, score);
    card.append(header);

    const statusRow = document.createElement("div");
    statusRow.className = "job-status-row";
    const statusLabels = { new: "New", known: "Previously seen", rediscovered: "Rediscovered" };
    const status = document.createElement("span");
    status.className = `job-status-chip discovery-${job.discovery_status || "untracked"}`;
    status.textContent = statusLabels[job.discovery_status] || "History starts with next discovery";
    statusRow.append(status);
    if (job.discovery_freshness) {
      const freshness = document.createElement("span");
      freshness.className = `job-status-chip freshness-${job.discovery_freshness}`;
      freshness.textContent = `${job.discovery_freshness[0].toUpperCase()}${job.discovery_freshness.slice(1)} · last seen ${job.last_seen_at ? new Date(job.last_seen_at).toLocaleDateString() : "unknown"}`;
      statusRow.append(freshness);
    }
    card.append(statusRow);

    const meta = document.createElement("div");
    meta.className = "job-opening-meta";
    [job.salary_text, job.work_arrangement, job.employment_type, job.experience_required]
      .filter(Boolean)
      .slice(0, 4)
      .forEach((value) => {
        const chip = document.createElement("span");
        chip.textContent = value;
        meta.append(chip);
      });
    if (meta.childElementCount) card.append(meta);
    if (job.tailored_resume) card.append(buildTailoredResumeRow(job.tailored_resume));

    const actions = document.createElement("div");
    actions.className = "job-opening-actions-row";
    const listingUrl = safeExternalUrl(job.canonical_url);
    const applicationUrl = safeExternalUrl(job.application_url);
    if (listingUrl) {
      const link = document.createElement("a");
      link.className = "secondary-button compact-button";
      link.href = listingUrl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = job.source_name ? `Source: ${job.source_name} ↗` : "Open original listing ↗";
      actions.append(link);
    }
    if (applicationUrl && applicationUrl !== listingUrl) {
      const link = document.createElement("a");
      link.className = "secondary-button compact-button";
      link.href = applicationUrl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Open application page ↗";
      actions.append(link);
    }

    const details = document.createElement("details");
    details.className = "job-opening-details";
    const summary = document.createElement("summary");
    summary.textContent = "Match, source, discovery history and description";
    details.append(summary);
    const historyPanel = document.createElement("div");
    historyPanel.className = "job-history-panel muted small";
    historyPanel.textContent = "Expand to load discovery observations.";
    details.append(historyPanel);
    let historyLoaded = false;
    details.addEventListener("toggle", async () => {
      if (!details.open || historyLoaded) return;
      historyLoaded = true;
      historyPanel.textContent = "Loading discovery history…";
      try {
        const history = await api(`/jobs/openings/${encodeURIComponent(job.id)}/discovery-history?limit=10`);
        historyPanel.replaceChildren();
        if (!history.length) {
          historyPanel.textContent = "No run-level observations are recorded yet. History begins with the first discovery run after 1B is installed.";
          return;
        }
        for (const entry of history) {
          const line = document.createElement("div");
          const observed = entry.seen_at ? new Date(entry.seen_at).toLocaleString() : "Unknown time";
          line.textContent = `${observed} · ${statusLabels[entry.discovery_status] || entry.discovery_status} · ${entry.trigger} run (${entry.run_status})`;
          historyPanel.append(line);
        }
      } catch (error) {
        historyLoaded = false;
        historyPanel.textContent = `Could not load discovery history: ${error.message}`;
      }
    });

    const detailMeta = document.createElement("div");
    detailMeta.className = "job-opening-meta job-opening-meta-secondary";
    [job.source_name || job.source_domain, job.source_type, job.verification_status,
      job.first_seen_at ? `First seen ${new Date(job.first_seen_at).toLocaleDateString()}` : null,
      job.last_checked_at ? `Last checked ${new Date(job.last_checked_at).toLocaleDateString()}` : null,
      `${Math.round((job.extraction_confidence || 0) * 100)}% extraction confidence`]
      .filter(Boolean)
      .forEach((value) => {
        const chip = document.createElement("span");
        chip.textContent = value;
        detailMeta.append(chip);
      });
    if (detailMeta.childElementCount) details.append(detailMeta);

    if (job.match?.reasons?.length) {
      const reasons = document.createElement("ul");
      reasons.className = "job-match-reasons";
      for (const reason of job.match.reasons.slice(0, 3)) {
        const item = document.createElement("li");
        item.textContent = reason;
        reasons.append(item);
      }
      details.append(reasons);
    }

    if (job.match?.missing_skills?.length) {
      const missing = document.createElement("p");
      missing.className = "job-missing-skills";
      missing.textContent = `Skills not found in profile: ${job.match.missing_skills.join(", ")}`;
      details.append(missing);
    }

    const description = document.createElement("p");
    description.className = "job-opening-description";
    description.textContent = job.description || "No description stored.";
    details.append(description);
    actions.append(details);
    card.append(actions);
    container.append(card);
  }
}

function renderJobOpeningsPagination() {
  const controls = $("jobOpeningsPageControls");
  const summary = $("jobOpeningsPageSummary");
  if (!controls || !summary) return;
  controls.replaceChildren();

  const pageCount = Math.max(1, Math.ceil(jobOpeningsTotal / jobOpeningsPageSize));
  const firstItem = jobOpeningsTotal ? (jobOpeningsPage - 1) * jobOpeningsPageSize + 1 : 0;
  const lastItem = Math.min(jobOpeningsPage * jobOpeningsPageSize, jobOpeningsTotal);
  summary.textContent = jobOpeningsTotal
    ? `Showing ${firstItem}–${lastItem} of ${jobOpeningsTotal}`
    : "No openings to display";

  const addButton = (label, page, options = {}) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `job-page-button${options.active ? " active" : ""}`;
    button.textContent = label;
    button.disabled = Boolean(options.disabled);
    if (options.active) button.setAttribute("aria-current", "page");
    button.addEventListener("click", () => {
      if (page === jobOpeningsPage || page < 1 || page > pageCount) return;
      jobOpeningsPage = page;
      loadJobOpenings().catch((error) => toast(`Could not load job page: ${error.message}`));
    });
    controls.append(button);
  };

  addButton("Previous", jobOpeningsPage - 1, { disabled: jobOpeningsPage <= 1 });
  const startPage = Math.max(1, Math.min(jobOpeningsPage - 2, pageCount - 4));
  const endPage = Math.min(pageCount, startPage + 4);
  for (let page = startPage; page <= endPage; page += 1) {
    addButton(String(page), page, { active: page === jobOpeningsPage });
  }
  addButton("Next", jobOpeningsPage + 1, { disabled: jobOpeningsPage >= pageCount });
}

async function loadJobOpenings() {
  const requestSequence = ++jobOpeningsRequestSequence;
  const requestedPage = jobOpeningsPage;
  const params = new URLSearchParams({
    limit: String(jobOpeningsPageSize),
    offset: String((requestedPage - 1) * jobOpeningsPageSize),
  });
  const query = $("jobOpeningsSearch").value.trim();
  const category = $("jobOpeningsCategory").value;
  const minScore = $("jobOpeningsMinScore").value;
  const discoveryStatus = $("jobOpeningsDiscoveryStatus").value;
  const freshness = $("jobOpeningsFreshness").value;
  const sortBy = $("jobOpeningsSort").value;
  const sortOrder = $("jobOpeningsSortOrder").value;
  if (query) params.set("q", query);
  if (category) params.set("category", category);
  if (minScore) params.set("min_score", minScore);
  if (discoveryStatus) params.set("discovery_status", discoveryStatus);
  if (freshness) params.set("freshness", freshness);
  params.set("sort_by", sortBy);
  params.set("sort_order", sortOrder);

  const result = await api(`/jobs/openings?${params.toString()}`);
  if (requestSequence !== jobOpeningsRequestSequence) return;

  jobOpeningsTotal = Number(result.total || 0);
  const pageCount = Math.max(1, Math.ceil(jobOpeningsTotal / jobOpeningsPageSize));
  if (jobOpeningsPage > pageCount) {
    jobOpeningsPage = pageCount;
    return loadJobOpenings();
  }

  renderJobOpenings(result.items || []);
  $("jobOpeningsCount").textContent = `${jobOpeningsTotal} saved opening${jobOpeningsTotal === 1 ? "" : "s"}`;
  renderJobOpeningsPagination();
  jobOpeningsLoaded = true;
}

async function loadJobDiscoveryStatus() {
  try {
    const result = await api("/jobs/discovery/status");
    const nextRun = result.next_run_at ? new Date(result.next_run_at).toLocaleString() : "not scheduled";
    $("jobDiscoveryStatus").textContent = result.enabled
      ? `Automatic discovery is enabled · ${result.cron_expression} (${result.timezone}) · Next run ${nextRun}`
      : `Automatic discovery is not enabled · ${result.cron_expression} (${result.timezone})`;
  } catch (error) {
    $("jobDiscoveryStatus").textContent = `Could not load discovery schedule: ${error.message}`;
  }
}

const REPORT_STATUS_LABELS = {
  awaiting_resumes: "Waiting for tailored resumes",
  sending: "Sending report",
  sent: "Report emailed",
  unknown: "Delivery uncertain",
};

function buildRunReportRow(run) {
  const wrap = document.createElement("div");
  wrap.className = "run-report-row";
  const status = document.createElement("span");
  status.className = `report-status report-${run.report.status}`;
  status.textContent = REPORT_STATUS_LABELS[run.report.status] || run.report.status;
  wrap.append(status);
  const count = document.createElement("span");
  count.className = "muted small";
  const n = run.report.attached_resume_count || 0;
  count.textContent = n ? `${n} tailored resume${n === 1 ? "" : "s"}` : "workbook only";
  wrap.append(count);
  if (run.report.has_zip) {
    const link = document.createElement("a");
    link.className = "secondary-button compact-button";
    link.href = `${API}/jobs/discovery/runs/${run.id}/resumes.zip`;
    link.textContent = "Download ZIP";
    wrap.append(link);
  }
  return wrap;
}

async function loadJobDiscoveryRuns() {
  try {
    const runs = await api("/jobs/discovery/runs?limit=10");
    const container = $("jobDiscoveryRuns");
    container.replaceChildren();
    if (!runs.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No discovery runs yet.";
      container.append(empty);
      return;
    }
    for (const run of runs) {
      const row = document.createElement("div");
      row.className = "job-run-row";
      const summary = document.createElement("div");
      const heading = document.createElement("strong");
      heading.textContent = `${run.trigger} · ${run.status}`;
      const time = document.createElement("span");
      time.textContent = run.started_at ? new Date(run.started_at).toLocaleString() : "Unknown time";
      summary.append(heading, time);
      const counts = document.createElement("span");
      counts.className = "muted small";
      counts.textContent = `${run.candidate_count ?? 0} candidates · ${run.fetched_count} fetched · ${run.inserted_count} new · ${run.updated_count} updated · ${run.rediscovered_count ?? 0} rediscovered · ${run.duplicate_count} duplicates · ${run.rejected_count} filtered · ${run.fetch_failed_count ?? 0} fetch failures · ${run.llm_processed_count ?? 0} Ollama extractions · ${run.hr_researched_count ?? 0} companies researched`;
      row.append(summary, counts);
      if (run.report) row.append(buildRunReportRow(run));
      if (run.errors?.length) {
        const errors = document.createElement("details");
        const label = document.createElement("summary");
        label.textContent = `${run.errors.length} warning(s)`;
        const text = document.createElement("p");
        text.textContent = run.errors.join("\n");
        errors.append(label, text);
        row.append(errors);
      }
      container.append(row);
    }
  } catch (error) {
    $("jobDiscoveryRuns").textContent = `Could not load discovery history: ${error.message}`;
  }
}

async function loadJobFundingLeads() {
  const container = $("jobFundingLeads");
  if (!container) return;
  try {
    const leads = await api("/jobs/hr/company-sources?source_type=funding_announcement&limit=30");
    container.replaceChildren();
    if (!leads.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No recent funding leads found yet. These are researched separately from verified vacancies.";
      container.append(empty);
      return;
    }
    for (const lead of leads) {
      const row = document.createElement("article");
      row.className = "job-opening-card";
      const heading = document.createElement("h3");
      heading.textContent = lead.company_name || "Unidentified company";
      const headline = document.createElement("p");
      headline.className = "muted small";
      headline.textContent = `${lead.evidence?.headline || "Public funding announcement"} · ${lead.evidence?.recency_status === "within_90_days" ? "dated within 90 days" : "publication date unverified"}`;
      row.append(heading, headline);
      if (lead.evidence?.snippet) {
        const snippet = document.createElement("p");
        snippet.textContent = lead.evidence.snippet;
        row.append(snippet);
      }
      const source = safeExternalUrl(lead.source_url);
      if (source) {
        const link = document.createElement("a");
        link.href = source;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "View funding announcement ↗";
        row.append(link);
      }
      container.append(row);
    }
  } catch (error) {
    container.textContent = `Could not load funding research: ${error.message}`;
  }
}

async function loadJobRecruiterContacts() {
  const container = $("jobRecruiterContacts");
  if (!container) return;
  try {
    const contacts = await api("/jobs/hr/contacts?min_confidence=60&limit=50");
    container.replaceChildren();
    if (!contacts.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No publicly verified recruiting contacts found yet. Research is limited to strong and possible job matches.";
      container.append(empty);
      return;
    }
    for (const contact of contacts) {
      const row = document.createElement("article");
      row.className = "job-opening-card";
      const heading = document.createElement("h3");
      heading.textContent = contact.full_name || contact.company_name;
      const role = document.createElement("p");
      role.className = "muted small";
      role.textContent = [contact.company_name, contact.job_title, `${contact.confidence}% evidence confidence`].filter(Boolean).join(" · ");
      row.append(heading, role);
      if (contact.email) {
        const email = document.createElement("p");
        email.textContent = contact.email;
        row.append(email);
      }
      const evidence = document.createElement("p");
      evidence.className = "muted small";
      evidence.textContent = contact.evidence_text || "Public source evidence recorded.";
      row.append(evidence);
      const source = safeExternalUrl(contact.source_url);
      if (source) {
        const link = document.createElement("a");
        link.href = source;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "View evidence source ↗";
        row.append(link);
      }
      container.append(row);
    }
  } catch (error) {
    container.textContent = `Could not load recruiter research: ${error.message}`;
  }
}

async function loadJobOpeningsPage() {
  $("jobOpeningsList").textContent = "Loading saved job openings…";
  await Promise.all([
    loadJobOpenings().catch((error) => {
      $("jobOpeningsList").textContent = `Could not load job openings: ${error.message}`;
    }),
    loadJobDiscoveryStatus(),
    loadJobDiscoveryRuns(),
    loadJobRecruiterContacts(),
    loadJobFundingLeads(),
    loadLatestResumeBatch(),
  ]);
}

$("careerProfileTab").addEventListener("click", () => switchJobsPanel("profile"));
$("jobOpeningsTab").addEventListener("click", () => switchJobsPanel("openings"));
$("refreshJobOpeningsButton").addEventListener("click", () => loadJobOpeningsPage());
$("refreshJobRunsButton").addEventListener("click", () => loadJobDiscoveryRuns());
$("runResumeManagerButton").addEventListener("click", startResumeManagerBatch);
$("cancelResumeBatchButton").addEventListener("click", cancelResumeManagerBatch);
$("resumeVersionHistory").addEventListener("click", handleResumeVersionAction);

for (const id of ["jobOpeningsSearch", "jobOpeningsCategory", "jobOpeningsMinScore", "jobOpeningsDiscoveryStatus", "jobOpeningsFreshness", "jobOpeningsSort", "jobOpeningsSortOrder"]) {
  $(id).addEventListener(id === "jobOpeningsSearch" ? "input" : "change", () => {
    if (jobOpeningsSearchTimer) clearTimeout(jobOpeningsSearchTimer);
    jobOpeningsSearchTimer = setTimeout(() => {
      jobOpeningsPage = 1;
      loadJobOpenings().catch((error) => toast(`Could not filter openings: ${error.message}`));
    }, id === "jobOpeningsSearch" ? 300 : 0);
  });
}

$("jobOpeningsPageSize").addEventListener("change", () => {
  const selected = Number.parseInt($("jobOpeningsPageSize").value, 10);
  jobOpeningsPageSize = [5, 10, 20].includes(selected) ? selected : 10;
  jobOpeningsPage = 1;
  loadJobOpenings().catch((error) => toast(`Could not change page size: ${error.message}`));
});

$("runJobDiscoveryButton").addEventListener("click", async () => {
  if (jobDiscoveryRunning) return;
  if (careerProfileDirty) {
    toast("Save your career profile before running job discovery.");
    switchJobsPanel("profile");
    return;
  }
  const button = $("runJobDiscoveryButton");
  jobDiscoveryRunning = true;
  button.disabled = true;
  button.textContent = "Searching and verifying…";
  $("jobDiscoveryStatus").textContent = "Searching public job sources and verifying individual listings. This may take a little while.";
  try {
    const result = await api("/jobs/discovery/run", {
      method: "POST",
      body: JSON.stringify({ max_candidates: 100 }),
    });
    $("jobDiscoveryStatus").textContent = `Run ${result.status}: ${result.queries?.length || 0} queries · ${result.candidate_count || 0} unique candidate pages · ${result.fetched_count} fetched · ${result.inserted_count} new · ${result.updated_count} updated · ${result.duplicate_count} duplicates · ${result.rejected_count} filtered · ${result.llm_processed_count || 0} local Ollama extractions · ${result.hr_researched_count || 0} companies researched.`;
    await loadJobOpeningsPage();
    toast(`Job discovery finished: ${result.inserted_count} new openings.`);
  } catch (error) {
    $("jobDiscoveryStatus").textContent = error.message;
    toast(`Job discovery failed: ${error.message}`);
  } finally {
    jobDiscoveryRunning = false;
    button.disabled = false;
    button.textContent = "Search for jobs now";
  }
});

// ---------------------------------------------------------------------------
// Pairing
// ---------------------------------------------------------------------------

$("pairingForm").addEventListener("submit", async (event) => {
  event.preventDefault();

  const button = event.submitter;
  const input = $("pairingCode");
  const error = $("pairingError");

  const pairingCode = input.value.trim();

  error.textContent = "";
  button.disabled = true;
  button.textContent = "Connecting…";

  try {
    await api("/auth/pair", {
      method: "POST",
      body: JSON.stringify({
        pairing_code: pairingCode,
      }),
    });

    input.value = "";

    showApp();
    await initializeApp();

    toast("Device paired successfully.");
  } catch (err) {
    error.textContent = err.message;
  } finally {
    button.disabled = false;
    button.textContent = "Connect securely";
  }
});

// ---------------------------------------------------------------------------
// Notifications
// ---------------------------------------------------------------------------

async function loadNotifications() {
  try {
    notifications = await api("/notifications?limit=100&offset=0");

    renderNotifications();

    setConnection(true, "Connected");

    $("lastUpdated").textContent = `Updated ${new Date().toLocaleTimeString()}`;
  } catch (err) {
    if (!err.message.includes("session")) {
      setConnection(false, "Connection issue");
      toast(err.message);
    }
  }
}

function renderNotifications() {
  const list = $("notificationList");

  const unread = notifications.filter((item) => !item.read_at).length;

  $("notificationCount").textContent =
    `${notifications.length} total · ${unread} unread`;

  if (notifications.length === 0) {
    list.innerHTML =
      '<div class="empty-state">You’re all caught up. No notifications yet.</div>';
    return;
  }

  list.replaceChildren();

  for (const item of notifications) {
    const card = document.createElement("article");
    card.className = `notification ${item.read_at ? "" : "unread"}`;

    const top = document.createElement("div");
    top.className = "notification-top";

    const title = document.createElement("h3");
    title.textContent = item.title;

    const priority = document.createElement("span");
    priority.className = `priority ${String(item.priority || "").toLowerCase()}`;
    priority.textContent = item.priority || "normal";

    top.append(title, priority);

    const body = document.createElement("p");
    body.textContent = item.body;

    const meta = document.createElement("div");
    meta.className = "notification-meta";

    const category = document.createElement("span");
    category.className = "category";
    category.textContent = item.category || "general";

    const date = document.createElement("span");
    date.textContent = new Date(item.created_at).toLocaleString();

    meta.append(category, date);

    if (!item.read_at) {
      const readButton = document.createElement("button");

      readButton.className = "read-button";
      readButton.textContent = "Mark as read";

      readButton.addEventListener("click", () => {
        markAsRead(item.id);
      });

      meta.append(readButton);
    }

    card.append(top, body, meta);
    list.append(card);
  }
}

async function markAsRead(id) {
  try {
    await api(`/notifications/${encodeURIComponent(id)}/read`, {
      method: "PATCH",
      body: JSON.stringify({}),
    });

    const item = notifications.find((entry) => entry.id === id);

    if (item) {
      item.read_at = new Date().toISOString();
    }

    renderNotifications();
  } catch (err) {
    toast(err.message);
  }
}

$("refreshButton").addEventListener("click", loadNotifications);

// ---------------------------------------------------------------------------
// Web Push
// ---------------------------------------------------------------------------

function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);

  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");

  const raw = atob(base64);

  return Uint8Array.from(raw, (char) => char.charCodeAt(0));
}

async function setupPush() {
  const title = $("pushTitle");
  const description = $("pushDescription");
  const button = $("enablePushButton");

  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    title.textContent = "Push notifications unavailable";
    description.textContent = "This browser does not support Web Push.";

    button.classList.add("hidden");
    return;
  }

  try {
    const config = await api("/config");
    if (!config.web_push_enabled || !config.vapid_public_key) {
      title.textContent = "Desktop notifications not configured";
      description.textContent = "Web Push is disabled on this server. Job discovery and the rest of Home AI remain available.";
      button.classList.add("hidden");
      return;
    }

    serviceWorkerRegistration = await navigator.serviceWorker.register(
      "/sw.js",
      { scope: "/" },
    );

    const existing =
      await serviceWorkerRegistration.pushManager.getSubscription();

    if (existing) {
      await saveSubscription(existing);

      title.textContent = "Desktop notifications enabled";
      description.textContent = "This browser is registered to receive alerts.";

      button.textContent = "Refresh subscription";
    } else {
      title.textContent = "Enable desktop notifications";
      description.textContent = "Allow notifications and register this device.";

      button.textContent = "Enable";
    }

    button.disabled = false;

    button.onclick = () => {
      enablePush(config.vapid_public_key);
    };
  } catch (err) {
    title.textContent = "Push setup needs attention";
    description.textContent = err.message;

    button.textContent = "Retry";
    button.disabled = false;
    button.onclick = setupPush;
  }
}

async function enablePush(publicKey) {
  const button = $("enablePushButton");

  button.disabled = true;
  button.textContent = "Enabling…";

  try {
    const permission = await Notification.requestPermission();

    if (permission !== "granted") {
      throw new Error(
        permission === "denied"
          ? "Notifications are blocked in browser settings."
          : "Notification permission was not granted.",
      );
    }

    if (!serviceWorkerRegistration) {
      serviceWorkerRegistration = await navigator.serviceWorker.register(
        "/sw.js",
        { scope: "/" },
      );
    }

    let subscription =
      await serviceWorkerRegistration.pushManager.getSubscription();

    if (!subscription) {
      subscription = await serviceWorkerRegistration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(publicKey),
      });
    }

    await saveSubscription(subscription);

    $("pushTitle").textContent = "Desktop notifications enabled";

    $("pushDescription").textContent =
      "This browser is registered to receive alerts.";

    button.textContent = "Refresh subscription";

    toast("This device is registered for push notifications.");
  } catch (err) {
    toast(err.message);
    button.textContent = "Try again";
  } finally {
    button.disabled = false;
  }
}

async function saveSubscription(subscription) {
  const data = subscription.toJSON();

  await api("/subscriptions", {
    method: "POST",
    body: JSON.stringify({
      device_name: navigator.userAgent.includes("Mac")
        ? "Mac desktop"
        : "Desktop browser",

      platform: "desktop",
      endpoint: data.endpoint,
      keys: data.keys,
      user_agent: navigator.userAgent,
    }),
  });
}

// ---------------------------------------------------------------------------
// Chat rendering
// ---------------------------------------------------------------------------

function showChatWelcome() {
  $("chatMessages").replaceChildren();

  const welcome = document.createElement("div");
  welcome.className = "chat-welcome";

  const mark = document.createElement("div");
  mark.className = "welcome-mark";
  mark.textContent = "H";

  const heading = document.createElement("h2");
  heading.textContent = "How can I help?";

  const description = document.createElement("p");
  description.textContent =
    "Your private assistant, running on your own hardware.";

  welcome.append(mark, heading, description);
  $("chatMessages").append(welcome);
}
function clearChat() {
  showChatWelcome();

  $("chatTitle").textContent = "New conversation";

  applyGenerationSettings(defaultGenerationSettings);

  $("thinkingPanel").classList.add("hidden");
  $("thinkingContent").textContent = "";

  $("chatInput").value = "";
  setChatStatus("Ready");
}

function scrollChatToBottom() {
  const messages = $("chatMessages");
  messages.scrollTop = messages.scrollHeight;
}

// Turns [label](url) and bare http(s) URLs into links. Only same-origin /pwa/
// paths and http(s) URLs are allowed; everything else stays plain text.
const CHAT_LINK_PATTERN = /\[([^\]\n]{1,80})\]\((\/pwa\/[^\s)]+|https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;

function appendLinkedText(parent, text) {
  let last = 0;
  for (const match of text.matchAll(CHAT_LINK_PATTERN)) {
    if (match.index > last) parent.append(text.slice(last, match.index));
    const href = match[2] || match[3];
    const link = document.createElement("a");
    link.href = href;
    link.textContent = match[1] || href;
    if (!href.startsWith("/pwa/")) {
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
    parent.append(link);
    last = match.index + match[0].length;
  }
  if (last < text.length) parent.append(text.slice(last));
}

function renderMessageContent(container, content) {
  container.replaceChildren();

  const parts = String(content || "").split(/```([\s\S]*?)```/g);

  parts.forEach((part, index) => {
    if (!part) return;

    if (index % 2 === 1) {
      const pre = document.createElement("pre");
      const code = document.createElement("code");

      code.textContent = part.replace(/^\w+\n/, "");

      pre.append(code);
      container.append(pre);
    } else {
      const paragraph = document.createElement("p");

      appendLinkedText(paragraph, part);
      container.append(paragraph);
    }
  });
}

function addMessage(role, content = "") {
  $("chatMessages").querySelector(".chat-welcome, .empty-state")?.remove();

  const message = document.createElement("article");
  message.className = `message ${role}`;

  const label = document.createElement("div");
  label.className = "message-role";
  label.textContent = role === "user" ? "You" : "Home AI";

  const body = document.createElement("div");
  body.className = "message-content";

  renderMessageContent(body, content);

  message.append(label, body);

  $("chatMessages").append(message);

  scrollChatToBottom();

  return body;
}

// ---------------------------------------------------------------------------
// Conversation history
// ---------------------------------------------------------------------------

function renderConversationList() {
  const list = $("conversationList");

  list.replaceChildren();

  if (!conversations.length) {
    const empty = document.createElement("div");

    empty.className = "empty-state";
    empty.textContent = "No conversations yet.";

    list.append(empty);
    return;
  }

  for (const conversation of conversations) {
    const item = document.createElement("div");
    item.className = "conversation-item";

    const select = document.createElement("button");

    select.className = "conversation-select";
    select.classList.toggle("active", conversation.id === activeConversationId);

    select.textContent = conversation.title || "New conversation";

    select.title = select.textContent;

    select.addEventListener("click", () => {
      openConversation(conversation.id);
    });

    const remove = document.createElement("button");

    remove.className = "conversation-delete";
    remove.textContent = "×";
    remove.title = "Delete conversation";
    remove.setAttribute("aria-label", "Delete conversation");

    remove.addEventListener("click", () => {
      deleteConversation(conversation.id);
    });

    item.append(select, remove);
    list.append(item);
  }
}

async function loadConversations() {
  try {
    const result = await api("/conversations?limit=100&offset=0");

    conversations = result.conversations || [];

    renderConversationList();
  } catch (err) {
    if (!err.message.includes("session")) {
      toast(`Could not load conversations: ${err.message}`);
    }
  }
}

async function openConversation(id) {
  if (isGenerating) {
    toast("Stop the current response before switching conversations.");
    return;
  }

  try {
    const result = await api(`/conversations/${encodeURIComponent(id)}`);

    activeConversationId = id;

    const conversation = result.conversation;
    const messages = result.messages || conversation?.messages || [];
    applyGenerationSettings(conversation || {});
    $("chatTitle").textContent = conversation?.title || "Conversation";

    $("chatMessages").replaceChildren();

    $("thinkingPanel").classList.add("hidden");
    $("thinkingContent").textContent = "";

    if (!messages.length) {
      const empty = document.createElement("div");

      empty.className = "empty-state";
      empty.textContent = "No messages in this conversation.";

      $("chatMessages").append(empty);
    }

    for (const message of messages) {
      addMessage(message.role, message.content);
    }

    renderConversationList();
    switchView("chat");
  } catch (err) {
    toast(err.message);
  }
}

async function deleteConversation(id) {
  if (isGenerating) {
    toast("Stop the current response before deleting a conversation.");
    return;
  }

  if (!confirm("Delete this conversation permanently?")) {
    return;
  }

  try {
    await api(`/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });

    conversations = conversations.filter((item) => item.id !== id);

    if (activeConversationId === id) {
      activeConversationId = null;
      clearChat();
    }

    renderConversationList();

    toast("Conversation deleted.");
  } catch (err) {
    toast(err.message);
  }
}

$("newChatButton").addEventListener("click", () => {
  if (isGenerating) {
    toast("Stop the current response before starting a new chat.");
    return;
  }

  activeConversationId = null;

  clearChat();
  renderConversationList();

  switchView("chat");
  $("chatInput").focus();
});

$("refreshConversationsButton").addEventListener("click", loadConversations);

// ---------------------------------------------------------------------------
// Streaming protocol
// ---------------------------------------------------------------------------

function parseSSEFrame(frame) {
  let eventName = "message";
  const dataLines = [];

  for (const line of frame.replace(/\r/g, "").split("\n")) {
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }

  if (!dataLines.length) return null;

  const rawData = dataLines.join("\n");

  let payload;

  try {
    payload = JSON.parse(rawData);
  } catch {
    payload = { content: rawData };
  }

  return { eventName, payload };
}

function processChatEvent(eventName, payload, state) {
  if (eventName === "thinking") {
    const thinking = payload.content || payload.thinking || "";

    if (thinking) {
      $("thinkingContent").textContent += thinking;

      const pre = $("thinkingContent");
      pre.scrollTop = pre.scrollHeight;
    }
  }

  if (eventName === "token") {
    const token = payload.content || payload.token || "";

    state.answer += token;

    renderMessageContent(state.answerElement, state.answer);

    scrollChatToBottom();
  }

  if (eventName === "error") {
    throw new Error(
      payload.message ||
        payload.error ||
        "The model failed to generate a response.",
    );
  }

  if (eventName === "done") {
    state.doneReceived = true;

    if (payload.conversation_id) {
      state.conversationId = payload.conversation_id;
    }
  }
}

// ---------------------------------------------------------------------------
// Chat generation
// ---------------------------------------------------------------------------

function setGenerating(value) {
  isGenerating = value;

  $("sendButton").disabled = value;
  $("chatInput").disabled = value;

  $("stopButton").classList.toggle("hidden", !value);

  $("sendButton").textContent = value ? "Generating…" : "Send ↑";

  if (value) {
    setChatStatus("Generating response");
  } else {
    setChatStatus("Ready");
  }
    ["modelSelect", "temperatureInput", "numPredictInput"].forEach((id) => {
      $(id).disabled = value || availableModels.length === 0;
    });

    updateReasoningAvailability();
}

async function sendChatMessage(message) {
  const userMessage = message.trim();

  if (!userMessage || isGenerating) return;
  const generationSettings = readGenerationSettings();
  addMessage("user", userMessage);

  const answerElement = addMessage("assistant", "");

  $("chatInput").value = "";

  $("thinkingContent").textContent = "";
  $("thinkingPanel").classList.remove("hidden");

  const thinkingDetails = $("thinkingPanel").querySelector("details");

  thinkingDetails.open = true;

  chatAbortController = new AbortController();

  const state = {
    answer: "",
    answerElement,
    doneReceived: false,
    conversationId: activeConversationId,
  };

  setGenerating(true);

  try {
    const response = await fetch(`${API}/chat/stream`, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({
        conversation_id: activeConversationId,
        message: userMessage,
        ...generationSettings,
      }),
      signal: chatAbortController.signal,
    });

    if (response.status === 401) {
      showPairing();
      throw new Error("Session expired. Please pair again.");
    }

    if (!response.ok) {
      const errorText = await response.text();

      throw new Error(errorText || `Server returned ${response.status}`);
    }

    if (!response.body) {
      throw new Error("This browser does not support response streaming.");
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();

    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();

      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      // Handle both LF and CRLF SSE frame boundaries.
      buffer = buffer.replace(/\r\n/g, "\n");

      let boundary;

      while ((boundary = buffer.indexOf("\n\n")) !== -1) {
        const frame = buffer.slice(0, boundary);

        buffer = buffer.slice(boundary + 2);

        const parsed = parseSSEFrame(frame);

        if (parsed) {
          processChatEvent(parsed.eventName, parsed.payload, state);
        }
      }
    }

    buffer += decoder.decode();

    if (buffer.trim()) {
      const parsed = parseSSEFrame(buffer);

      if (parsed) {
        processChatEvent(parsed.eventName, parsed.payload, state);
      }
    }

    if (!state.doneReceived) {
      throw new Error("The response stream ended before completion.");
    }

    if (!state.answer.trim()) {
      throw new Error("The model returned an empty answer.");
    }

    activeConversationId = state.conversationId;

    await loadConversations();

    // A newly created conversation may have received its ID
    // in the done event or can be recovered from the history.
    if (!activeConversationId && conversations.length) {
      activeConversationId = conversations[0].id;
    }

    if (activeConversationId) {
      const current = conversations.find(
        (item) => item.id === activeConversationId,
      );

      if (current) {
        $("chatTitle").textContent = current.title || "Conversation";
      }
    }

    renderConversationList();

    setChatStatus("Response complete");
  } catch (err) {
    if (err.name === "AbortError") {
      setChatStatus("Generation stopped");

      if (!state.answer.trim()) {
        renderMessageContent(answerElement, "Generation stopped.");
      }
    } else {
      setChatStatus("Generation failed", true);
      toast(err.message);

      if (!state.answer.trim()) {
        renderMessageContent(
          answerElement,
          `Unable to generate a response: ${err.message}`,
        );
      }
    }
  } finally {
    chatAbortController = null;

    setGenerating(false);

    $("chatInput").focus();
  }
}

$("chatForm").addEventListener("submit", (event) => {
  event.preventDefault();

  sendChatMessage($("chatInput").value);
});

$("chatInput").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("chatForm").requestSubmit();
  }
});

$("stopButton").addEventListener("click", () => {
  if (chatAbortController) {
    chatAbortController.abort();
  }
});

// ---------------------------------------------------------------------------
// Logout
// ---------------------------------------------------------------------------

$("logoutButton").addEventListener("click", async () => {
  try {
    if (chatAbortController) {
      chatAbortController.abort();
    }

    await api("/auth/logout", {
      method: "POST",
    });

    showPairing();

    $("pairingCode").value = "";

    toast("Device disconnected.");
  } catch (err) {
    toast(err.message);
  }
});

// ---------------------------------------------------------------------------
// PWA installation
// ---------------------------------------------------------------------------

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();

  deferredInstallPrompt = event;

  $("installButton").classList.remove("hidden");
});

$("installButton").addEventListener("click", async () => {
  if (!deferredInstallPrompt) return;

  deferredInstallPrompt.prompt();

  await deferredInstallPrompt.userChoice;

  deferredInstallPrompt = null;

  $("installButton").classList.add("hidden");
});


// ---------------------------------------------------------------------------
// STORY STUDIO FRONTEND
// ---------------------------------------------------------------------------

let storyProjects = [];
let storyEpisodes = [];
let storySelectedProjectId = null;
let storySelectedEpisodeId = null;
let storyProjectsLoaded = false;
let storyRequestInFlight = false;

function storySetStatus(message, isError = false) {
  const element = $("storyStudioStatus");
  element.textContent = message;
  element.classList.toggle("error", isError);
}

function storySetBusy(button, busy, busyLabel = "Working…") {
  if (!button) return;
  if (busy) {
    button.dataset.originalLabel = button.textContent;
    button.textContent = busyLabel;
    button.disabled = true;
  } else {
    button.textContent = button.dataset.originalLabel || button.textContent;
    button.disabled = false;
  }
}

function storyRenderProjects() {
  const list = $("storyProjectList");
  list.replaceChildren();

  if (!storyProjects.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No projects yet. Create your first story.";
    list.append(empty);
    return;
  }

  for (const project of storyProjects) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "story-project-item";
    button.classList.toggle("active", project.id === storySelectedProjectId);

    const title = document.createElement("strong");
    title.textContent = project.title;
    const status = document.createElement("span");
    status.textContent = project.status || "draft";

    button.append(title, status);
    button.addEventListener("click", () => selectStoryProject(project.id));
    list.append(button);
  }
}

function storyRenderEpisodes() {
  const list = $("storyEpisodeList");
  list.replaceChildren();

  if (!storyEpisodes.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No episodes yet. Create the first episode.";
    list.append(empty);
    return;
  }

  for (const episode of storyEpisodes) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "story-episode-item";
    button.classList.toggle("active", episode.id === storySelectedEpisodeId);
    const title = document.createElement("strong");
    title.textContent = episode.title;
    const status = document.createElement("span");
    status.textContent = episode.status || "draft";
    button.append(title, status);
    button.addEventListener("click", () => selectStoryEpisode(episode.id));
    list.append(button);
  }
}

async function loadStoryProjects() {
  if (storyRequestInFlight) return;
  storyRequestInFlight = true;
  storySetStatus("Loading projects…");

  try {
    storyProjects = await api("/story-studio/projects");
    storyProjectsLoaded = true;
    if (!storyProjects.some((item) => item.id === storySelectedProjectId)) {
      storySelectedProjectId = storyProjects[0]?.id || null;
      storySelectedEpisodeId = null;
    }
    storyRenderProjects();

    if (storySelectedProjectId) {
      await selectStoryProject(storySelectedProjectId);
    } else {
      $("storyNoProject").classList.remove("hidden");
      $("storyProjectWorkspace").classList.add("hidden");
      storySetStatus("No projects yet");
    }
  } catch (error) {
    storySetStatus(`Could not load projects: ${error.message}`, true);
    toast(error.message);
  } finally {
    storyRequestInFlight = false;
  }
}

async function selectStoryProject(projectId) {
  storySelectedProjectId = projectId;
  storySelectedEpisodeId = null;
  storyRenderProjects();

  const project = storyProjects.find((item) => item.id === projectId);
  if (!project) return;

  $("storyNoProject").classList.add("hidden");
  $("storyProjectWorkspace").classList.remove("hidden");
  $("storySelectedProjectTitle").textContent = project.title;
  $("storySelectedProjectDescription").textContent = project.description || "";
  $("storyEpisodeEditor").classList.add("hidden");
  $("storyNoEpisode").classList.remove("hidden");
  $("storyNarrationAudio").classList.add("hidden");
  storySetStatus("Loading episodes…");

  try {
    storyEpisodes = await api(`/story-studio/projects/${projectId}/episodes`);
    if (storySelectedProjectId !== projectId) return;
    storyRenderEpisodes();
    storySetStatus(`${storyEpisodes.length} episode(s)`);
    if (storyEpisodes.length) {
      await selectStoryEpisode(storyEpisodes[0].id);
    }
  } catch (error) {
    storySetStatus(`Could not load episodes: ${error.message}`, true);
    toast(error.message);
  }
}

async function selectStoryEpisode(episodeId) {
  const episode = storyEpisodes.find((item) => item.id === episodeId);
  if (!episode) return;

  storySelectedEpisodeId = episodeId;
  storyRenderEpisodes();

  $("storyEpisodeEditor").classList.remove("hidden");
  $("storyNoEpisode").classList.add("hidden");
  $("storyEditorTitle").textContent = episode.title;
  $("storyEpisodeEditTitle").value = episode.title || "";
  $("storyEpisodeSynopsis").value = episode.synopsis || "";
  $("storyEpisodeStory").value = episode.story_text || "";
  $("storyEpisodeNarration").value = episode.narration_text || "";
  $("storyEpisodeStatus").textContent = episode.status || "draft";
  $("storyEpisodeSaveStatus").textContent = "";
  $("storyNarrationAudio").pause();
  $("storyNarrationAudio").removeAttribute("src");
  $("storyNarrationAudio").classList.add("hidden");

  const hasNarration = Boolean(episode.narration_text?.trim());
  $("storyGenerateNarrationButton").disabled = !hasNarration;
  $("storyNarrationInfo").textContent = episode.narration_id
    ? `Generated · ${episode.narration_duration_seconds ?? "?"} seconds · ${episode.narration_sample_rate_hz ?? "?"} Hz`
    : hasNarration
      ? "Narration text saved. Ready to generate."
      : "Save narration text to enable generation.";

  if (episode.narration_id) {
    const audio = $("storyNarrationAudio");
    audio.src = `${API}/story-studio/narrations/${episode.narration_id}/final`;
    audio.classList.remove("hidden");
  }
}

$("storyNewProjectButton").addEventListener("click", () => {
  $("storyProjectForm").classList.toggle("hidden");
  $("storyProjectTitle").focus();
});

$("storyCancelProjectButton").addEventListener("click", () => {
  $("storyProjectForm").classList.add("hidden");
  $("storyProjectForm").reset();
});

$("storyProjectForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  storySetBusy(button, true, "Creating…");

  try {
    const project = await api("/story-studio/projects", {
      method: "POST",
      body: JSON.stringify({
        title: $("storyProjectTitle").value.trim(),
        description: $("storyProjectDescription").value.trim() || null,
      }),
    });
    storyProjects.unshift(project);
    storySelectedProjectId = project.id;
    storySelectedEpisodeId = null;
    $("storyProjectForm").reset();
    $("storyProjectForm").classList.add("hidden");
    storyRenderProjects();
    await selectStoryProject(project.id);
    toast("Project created.");
  } catch (error) {
    toast(`Could not create project: ${error.message}`);
  } finally {
    storySetBusy(button, false);
  }
});

$("storyNewEpisodeButton").addEventListener("click", () => {
  $("storyEpisodeForm").classList.toggle("hidden");
  $("storyEpisodeTitle").focus();
});

$("storyCancelEpisodeButton").addEventListener("click", () => {
  $("storyEpisodeForm").classList.add("hidden");
  $("storyEpisodeForm").reset();
});

$("storyEpisodeForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  storySetBusy(button, true, "Creating…");

  try {
    const episode = await api(
      `/story-studio/projects/${storySelectedProjectId}/episodes`,
      {
        method: "POST",
        body: JSON.stringify({ title: $("storyEpisodeTitle").value.trim() }),
      },
    );
    storyEpisodes.push(episode);
    $("storyEpisodeForm").reset();
    $("storyEpisodeForm").classList.add("hidden");
    storyRenderEpisodes();
    await selectStoryEpisode(episode.id);
    toast("Episode created.");
  } catch (error) {
    toast(`Could not create episode: ${error.message}`);
  } finally {
    storySetBusy(button, false);
  }
});

$("storyEpisodeEditForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!storySelectedEpisodeId) return;

  const button = event.submitter;
  storySetBusy(button, true, "Saving…");
  $("storyEpisodeSaveStatus").textContent = "Saving…";

  try {
    const updated = await api(`/story-studio/episodes/${storySelectedEpisodeId}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: $("storyEpisodeEditTitle").value.trim(),
        synopsis: $("storyEpisodeSynopsis").value,
        story_text: $("storyEpisodeStory").value,
        narration_text: $("storyEpisodeNarration").value,
      }),
    });

    storyEpisodes = storyEpisodes.map((item) =>
      item.id === updated.id ? updated : item
    );
    $("storyEditorTitle").textContent = updated.title;
    $("storyEpisodeStatus").textContent = updated.status || "draft";
    storyRenderEpisodes();
    $("storyEpisodeSaveStatus").textContent = "Saved.";
    $("storyGenerateNarrationButton").disabled = !updated.narration_text?.trim();
    $("storyNarrationInfo").textContent = updated.narration_id
      ? `Generated · ${updated.narration_duration_seconds ?? "?"} seconds`
      : updated.narration_text?.trim()
        ? "Narration text saved. Ready to generate."
        : "Save narration text to enable generation.";
    toast("Episode saved.");
  } catch (error) {
    $("storyEpisodeSaveStatus").textContent = "Save failed.";
    toast(`Could not save episode: ${error.message}`);
  } finally {
    storySetBusy(button, false);
  }
});

$("storyGenerateNarrationButton").addEventListener("click", async () => {
  if (!storySelectedEpisodeId) return;

  const button = $("storyGenerateNarrationButton");
  storySetBusy(button, true, "Generating…");
  $("storyNarrationInfo").textContent = "Generating Piper narration. This may take a little while…";

  try {
    // Persist the current editor contents before starting generation.
    const saved = await api(`/story-studio/episodes/${storySelectedEpisodeId}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: $("storyEpisodeEditTitle").value.trim(),
        synopsis: $("storyEpisodeSynopsis").value,
        story_text: $("storyEpisodeStory").value,
        narration_text: $("storyEpisodeNarration").value,
      }),
    });

    if (!saved.narration_text?.trim()) {
      throw new Error("Enter narration text before generating audio.");
    }

    const result = await api(`/story-studio/episodes/${storySelectedEpisodeId}/narrations`, {
      method: "POST",
    });

    storyEpisodes = storyEpisodes.map((item) =>
      item.id === saved.id
        ? { ...saved, narration_id: result.id,
            narration_duration_seconds: result.duration_seconds,
            narration_sample_rate_hz: result.sample_rate_hz,
            narration_channels: result.channels,
            narration_pitch_semitones: result.pitch_semitones,
            narration_speed: result.speed }
        : item
    );

    const audio = $("storyNarrationAudio");
    audio.src = result.audio_url;
    audio.classList.remove("hidden");
    $("storyNarrationInfo").textContent =
      `Generated · ${result.duration_seconds} seconds · ${result.sample_rate_hz} Hz · pitch ${result.pitch_semitones} · speed ${result.speed}×`;
    toast("Narration generated.");
  } catch (error) {
    $("storyNarrationInfo").textContent = `Generation failed: ${error.message}`;
    toast(`Narration generation failed: ${error.message}`);
  } finally {
    storySetBusy(button, false);
  }
});


// ---------------------------------------------------------------------------
// Story Studio deletion controls
// ---------------------------------------------------------------------------

$("storyDeleteProjectButton").addEventListener("click", async () => {
  const project = storyProjects.find(
    (item) => item.id === storySelectedProjectId
  );
  if (!project) return;

  const confirmed = window.confirm(
    `Delete project "${project.title}" and all its episodes? This cannot be undone.`
  );
  if (!confirmed) return;

  const button = $("storyDeleteProjectButton");
  storySetBusy(button, true, "Deleting…");

  try {
    await api(`/story-studio/projects/${project.id}`, {
      method: "DELETE",
    });

    storyProjects = storyProjects.filter((item) => item.id !== project.id);
    storyEpisodes = [];
    storySelectedProjectId = null;
    storySelectedEpisodeId = null;

    $("storyEpisodeEditor").classList.add("hidden");
    $("storyNoEpisode").classList.remove("hidden");
    $("storyNarrationAudio").pause();
    $("storyNarrationAudio").removeAttribute("src");
    $("storyNarrationAudio").classList.add("hidden");

    await loadStoryProjects();
    toast("Project deleted.");
  } catch (error) {
    toast(`Could not delete project: ${error.message}`);
  } finally {
    storySetBusy(button, false);
  }
});

$("storyDeleteEpisodeButton").addEventListener("click", async () => {
  const episode = storyEpisodes.find(
    (item) => item.id === storySelectedEpisodeId
  );
  if (!episode) return;

  const confirmed = window.confirm(
    `Delete episode "${episode.title}"? This cannot be undone.`
  );
  if (!confirmed) return;

  const button = $("storyDeleteEpisodeButton");
  storySetBusy(button, true, "Deleting…");

  try {
    await api(`/story-studio/episodes/${episode.id}`, {
      method: "DELETE",
    });

    storyEpisodes = storyEpisodes.filter((item) => item.id !== episode.id);
    storySelectedEpisodeId = null;

    $("storyNarrationAudio").pause();
    $("storyNarrationAudio").removeAttribute("src");
    $("storyNarrationAudio").classList.add("hidden");

    if (storyEpisodes.length) {
      storyRenderEpisodes();
      await selectStoryEpisode(storyEpisodes[0].id);
    } else {
      storyRenderEpisodes();
      $("storyEpisodeEditor").classList.add("hidden");
      $("storyNoEpisode").classList.remove("hidden");
      $("storyNarrationInfo").textContent = "No episode selected.";
      storySetStatus("No episodes yet");
    }

    toast("Episode deleted.");
  } catch (error) {
    toast(`Could not delete episode: ${error.message}`);
  } finally {
    storySetBusy(button, false);
  }
});

// Keep the generation button in sync with narration edits.
$("storyEpisodeNarration").addEventListener("input", () => {
  $("storyGenerateNarrationButton").disabled =
    !$("storyEpisodeNarration").value.trim();
});


// ---------------------------------------------------------------------------
// Application initialization
// ---------------------------------------------------------------------------

async function initializeApp() {
  showApp();
  switchView("chat");

 await loadModels();

 await Promise.all([loadNotifications(), loadConversations()]);
  await setupPush();

  if (refreshInterval) {
    clearInterval(refreshInterval);
  }

  refreshInterval = setInterval(() => {
    if (
      document.visibilityState === "visible" &&
      !$("inboxView").classList.contains("hidden")
    ) {
      loadNotifications();
    }
  }, 30000);
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

async function boot() {
  try {
    const response = await fetch(`${API}/notifications`, {
      credentials: "same-origin",
    });

    if (response.status === 401) {
      showPairing();
      return;
    }

    if (!response.ok) {
      throw new Error(`Server returned ${response.status}`);
    }

    await initializeApp();
  } catch (err) {
    showPairing();

    $("pairingError").textContent = err.message;
  }
}

boot();


// ---------------------------------------------------------------------------
// Story Studio AI generation runs
// ---------------------------------------------------------------------------

let storyActiveGenerationRunId = null;
let storyGenerationPollTimer = null;

async function storyPollAnimatic(jobId) {
  const result = $("storyGenerationResult");
  try {
    const job = await api(`/story-studio/animatics/${jobId}`);
    let status = result.querySelector("#storyAnimaticStatus");
    if (!status) {
      status = document.createElement("p");
      status.id = "storyAnimaticStatus";
      status.className = "muted small";
      result.append(status);
    }
    status.textContent = `Animatic: ${job.status} · ${job.stage || "working"}${job.progress != null ? ` · ${job.progress}%` : ""}`;
    if (job.status === "succeeded") {
      let video = result.querySelector("#storyAnimaticVideo");
      if (!video) {
        video = document.createElement("video");
        video.id = "storyAnimaticVideo";
        video.controls = true;
        video.playsInline = true;
        video.preload = "metadata";
        video.className = "story-animatic-video";
        result.append(video);
      }
      video.src = job.video_url;
      let link = result.querySelector("#storyAnimaticDownload");
      if (!link) {
        link = document.createElement("a");
        link.id = "storyAnimaticDownload";
        link.className = "secondary-button";
        link.textContent = "Open / download MP4";
        link.target = "_blank";
        link.rel = "noopener";
        result.append(link);
      }
      link.href = job.video_url;
      if (Array.isArray(job.shot_images) && job.shot_images.length) {
        let gallery = result.querySelector("#storyAnimaticImages");
        if (!gallery) {
          gallery = document.createElement("div");
          gallery.id = "storyAnimaticImages";
          gallery.className = "story-animatic-images";
          result.append(gallery);
        }
        gallery.replaceChildren();
        for (const imageUrl of job.shot_images) {
          const image = document.createElement("img");
          image.loading = "lazy";
          image.alt = "Generated storyboard shot";
          image.src = imageUrl;
          gallery.append(image);
        }
      }
      return;
    }
    if (job.status === "failed") {
      status.classList.add("error");
      status.textContent = `Animatic failed: ${job.error || "Unknown rendering error"}`;
      return;
    }
    window.setTimeout(() => storyPollAnimatic(jobId), 2500);
  } catch (error) {
    const status = result.querySelector("#storyAnimaticStatus") || document.createElement("p");
    status.id = "storyAnimaticStatus";
    status.className = "error small";
    status.textContent = `Could not refresh animatic: ${error.message}`;
    if (!status.isConnected) result.append(status);
  }
}

async function storyStartAnimatic(run, button) {
  button.disabled = true;
  button.textContent = "Queueing animatic…";
  try {
    const job = await api(`/story-studio/runs/${run.id}/animatic`, { method: "POST" });
    storyPollAnimatic(job.id);
  } catch (error) {
    button.disabled = false;
    button.textContent = "Create animatic MP4";
    toast(`Could not start animatic: ${error.message}`);
  }
}

function storyRenderGenerationRun(run) {
  const status = $("storyGenerationStatus");
  const result = $("storyGenerationResult");
  status.textContent = `Run ${run.status} · stage: ${run.current_stage} · attempts: ${run.attempt_count}`;
  result.replaceChildren();
  result.classList.remove("hidden");
  if (run.error) {
    const error = document.createElement("p");
    error.className = "error";
    error.textContent = run.error;
    result.append(error);
  }
  if (run.output) {
    const output = run.output;
    const heading = document.createElement("h4");
    heading.textContent = output.title || "Generated package";
    const synopsis = document.createElement("p");
    synopsis.textContent = output.synopsis || "";
    const summary = document.createElement("p");
    summary.className = "muted small";
    const shotCount = (output.scenes || []).reduce((total, scene) => total + (scene.shots || []).length, 0);
    summary.textContent = `${(output.scenes || []).length} scenes · ${shotCount} shots · ${output.characters?.length || 0} characters`;
    result.append(heading, synopsis, summary);
    const animaticButton = document.createElement("button");
    animaticButton.type = "button";
    animaticButton.className = "primary-button";
    animaticButton.textContent = "Create animatic MP4";
    animaticButton.addEventListener("click", () => storyStartAnimatic(run, animaticButton));
    result.append(animaticButton);
    for (const scene of output.scenes || []) {
      const sceneHeading = document.createElement("h5");
      sceneHeading.textContent = `Scene ${scene.scene_number}: ${scene.location}`;
      result.append(sceneHeading);
      for (const shot of scene.shots || []) {
        const shotText = document.createElement("p");
        shotText.textContent = `Shot ${shot.shot_number} · ${shot.duration_seconds}s · ${shot.framing}: ${shot.visual_action}`;
        result.append(shotText);
      }
    }
  }
  if (run.status === "awaiting_review") {
    const approve = document.createElement("button");
    approve.type = "button";
    approve.className = "primary-button";
    approve.textContent = "Apply to episode";
    approve.addEventListener("click", async () => {
      approve.disabled = true;
      try {
        const episode = await api(`/story-studio/runs/${run.id}/approve`, { method: "POST" });
        storyEpisodes = storyEpisodes.map((item) => item.id === episode.id ? episode : item);
        await selectStoryEpisode(episode.id);
        storySetStatus("Approved generated story package.");
        toast("Generated package applied to episode.");
        approve.remove();
      } catch (error) {
        approve.disabled = false;
        toast(`Could not apply package: ${error.message}`);
      }
    });
    result.append(approve);
  }
  if (["queued", "running"].includes(run.status)) {
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "secondary-button";
    cancel.textContent = "Cancel run";
    cancel.addEventListener("click", async () => {
      cancel.disabled = true;
      try {
        const updated = await api(`/story-studio/runs/${run.id}/cancel`, { method: "POST" });
        storyRenderGenerationRun(updated);
      } catch (error) {
        cancel.disabled = false;
        toast(`Could not cancel run: ${error.message}`);
      }
    });
    result.append(cancel);
  }
}

async function storyPollGenerationRun(runId) {
  if (storyGenerationPollTimer) clearTimeout(storyGenerationPollTimer);
  try {
    const run = await api(`/story-studio/runs/${runId}`);
    if (run.episode_id !== storySelectedEpisodeId) return;
    storyRenderGenerationRun(run);
    if (["queued", "running"].includes(run.status)) {
      storyGenerationPollTimer = setTimeout(() => storyPollGenerationRun(runId), 2500);
    }
  } catch (error) {
    $("storyGenerationStatus").textContent = `Could not refresh run: ${error.message}`;
  }
}

$("storyGeneratePackageButton").addEventListener("click", async () => {
  if (!storySelectedEpisodeId) return;
  const brief = $("storyGenerationBrief").value.trim();
  if (brief.length < 10) {
    toast("Add a creative brief of at least 10 characters.");
    return;
  }
  const button = $("storyGeneratePackageButton");
  storySetBusy(button, true, "Queueing…");
  try {
    const run = await api(`/story-studio/episodes/${storySelectedEpisodeId}/runs`, {
      method: "POST",
      body: JSON.stringify({
        mode: $("storyGenerationMode").value,
        brief,
        target_duration_seconds: Number($("storyGenerationDuration").value),
        aspect_ratio: $("storyGenerationAspect").value,
        visual_style: "stylized 3D animation",
      }),
    });
    storyActiveGenerationRunId = run.id;
    storyRenderGenerationRun(run);
    storyPollGenerationRun(run.id);
  } catch (error) {
    toast(`Could not start generation: ${error.message}`);
  } finally {
    storySetBusy(button, false);
  }
});

  // Restore the saved animatic whenever this episode is reopened.
  const animaticResult = $("storyGenerationResult");
  animaticResult.replaceChildren();
  animaticResult.classList.add("hidden");
  if (episode.animatic_job_id) {
    animaticResult.classList.remove("hidden");
    storyPollAnimatic(episode.animatic_job_id);
  }

  // Existing jobs are attached explicitly; never infer an episode from its title.
  let attachPanel = $("storyEpisodeAnimaticAttach");
  if (!attachPanel) {
    attachPanel = document.createElement("div");
    attachPanel.id = "storyEpisodeAnimaticAttach";
    attachPanel.className = "form-actions";
    const attachButton = document.createElement("button");
    attachButton.type = "button";
    attachButton.className = "secondary-button";
    attachButton.textContent = "Attach existing animatic";
    attachButton.addEventListener("click", async () => {
      const jobId = window.prompt("Enter the completed animatic job ID:");
      if (!jobId) return;
      const selectedId = storySelectedEpisodeId;
      attachButton.disabled = true;
      try {
        const attached = await api(`/story-studio/episodes/${selectedId}/animatic`, {
          method: "POST",
          body: JSON.stringify({ job_id: jobId.trim() }),
        });
        const selectedEpisode = storyEpisodes.find((item) => item.id === selectedId);
        if (selectedEpisode) selectedEpisode.animatic_job_id = attached.animatic_job_id;
        if (storySelectedEpisodeId === selectedId) {
          animaticResult.replaceChildren();
          animaticResult.classList.remove("hidden");
          storyPollAnimatic(attached.animatic_job_id);
        }
        toast("Animatic attached to episode.");
      } catch (error) {
        toast(`Could not attach animatic: ${error.message}`);
      } finally {
        attachButton.disabled = false;
      }
    });
    attachPanel.append(attachButton);
    $("storyEpisodeEditor").append(attachPanel);
  }


// ---------------------------------------------------------------------------
// Cutout Tales · script to cutout-explainer video, generated on the server
// ---------------------------------------------------------------------------

let cutoutPollTimer = null;
let cutoutBusy = false;

function cutoutEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function cutoutSetStatus(message, isError = false) {
  const element = $("cutoutStatus");
  element.textContent = message;
  element.classList.toggle("error", isError);
}

function cutoutUpdateCounts() {
  const text = $("cutoutScript").value;
  const words = text.trim() ? text.trim().split(/\s+/).length : 0;
  $("cutoutScriptCount").textContent = String(text.length);
  $("cutoutScriptMinutes").textContent = (words / 150).toFixed(1);
  $("cutoutSpeedValue").textContent = `${Number($("cutoutSpeed").value).toFixed(2).replace(/0$/, "")}×`;
}

let cutoutOptions = null;

async function cutoutLoadOptions() {
  if (!cutoutOptions) cutoutOptions = await api("/cutout-tales/options");
  return cutoutOptions;
}

function cutoutBuildPrompt(o) {
  const v = (id) => $(id).value.trim();
  const seconds = Number(v("cpLength"));
  const chars = Number(v("cpChars"));
  const words = Math.round(seconds * o.limits.words_per_second * 0.85);
  const names = v("cpNames");
  const voiceLine = (list) => list.map((x) => `${x.id} (${x.note})`).join("; ");
  const castRule = chars
    ? `Use the narrator plus exactly ${chars} named character${chars > 1 ? "s" : ""}${names ? ` called ${names}` : ""}. Never more than ${o.limits.max_speakers} speakers in total.`
    : "Use only the narrator (no named characters).";
  const stage = $("cutoutOrientation").value === "vertical"
    ? "The video is a vertical 9:16 reel: at most 2 characters are on screen at once, so keep scenes to one or two people talking."
    : "The video is landscape 16:9: up to 3 characters on screen at once.";
  return [
    `Write a ${seconds}-second ${v("cpGenre").toLowerCase()} short story script for a narrated cutout-animation video.`,
    "",
    `PREMISE: ${v("cpPremise") || "(choose an original premise)"}`,
    `TONE: ${v("cpTone")}.`,
    `OPENING: ${{ hook: "Grab attention in the very first sentence.", scene: "Open by setting the scene.", question: "Open with a question." }[v("cpHook")]}`,
    `ENDING: ${{ cliffhanger: "Finish on a cliffhanger: the final line is a short, chilling reveal by a character, so the story feels unfinished.", twist: "End on a twist that recontextualises the story.", resolved: "End with a satisfying resolution.", bittersweet: "End bittersweet.", moral: "End with a one-line moral." }[v("cpEnding")]}`,
    v("cpAvoid") ? `AVOID: ${v("cpAvoid")}.` : "",
    "",
    "OUTPUT FORMAT (strict, plain text only, no markdown, no scene headings, no stage directions, no emojis):",
    "- One spoken line per row. Rows without a name are the NARRATOR.",
    "- A character's line is written as `Name: what they say` (name, colon, line).",
    "- Optional voice override: `Name [voice_id]: line`. Voices are chosen automatically by name, so only add it when needed.",
    `- ${castRule}`,
    `- About ${words} spoken words in total (about ${seconds} seconds). At most ${o.limits.max_lines} lines. Each line one or two short sentences, under 25 words.`,
    "- Everything written is spoken aloud: no sound effects like *bang*, no parentheses, no brackets except the voice override. Write numbers and money the way they should be said (e.g. $1,000).",
    `- ${stage}`,
    "",
    "CRAFT:",
    "- Give characters distinct ways of speaking and a clear conflict between at least two of them.",
    "- Mention places naturally (street, office, rooftop, apartment, dining room, stage) because the scene art follows the words.",
    "- Build tension with short lines near the end. Use words like door, shadow, whisper, midnight, creaked when the mood calls for it: they trigger darker lighting and a door-and-silhouette reveal.",
    "- Dramatic words such as accused, thief, lied, betrayed, caught, trapped appear on screen as stamps, so use them at key beats.",
    "- Close-ups happen on a single speaker's question or exclamation, so end emotional beats with ? or !.",
    "",
    `AVAILABLE VOICES: narrator ${o.narrator.id} (${o.narrator.note}). Female: ${voiceLine(o.voices.female)}. Male: ${voiceLine(o.voices.male)}.`,
    "",
    "EXAMPLE OF THE FORMAT:",
    "Maya worked night shifts for a year to save a thousand dollars.",
    "Crane: The vault is empty. And your name is on the log.",
    "Maya: Then why is it signed with my name?",
    "Nobody answered. Somewhere behind her, a door creaked.",
    "Leo: You should have kept quiet, Maya.",
    "",
    "Return only the script.",
  ].filter((l, i, a) => l !== "" || a[i - 1] !== "").join("\n");
}

async function cutoutCheckScript() {
  const box = $("cutoutCheck");
  const script = $("cutoutScript").value.trim();
  box.classList.remove("hidden");
  if (!script) { box.textContent = "Paste a script first."; return; }
  box.textContent = "Checking…";
  try {
    const r = await api("/cutout-tales/check", { method: "POST", body: JSON.stringify({ script }) });
    box.replaceChildren();
    if (!r.ok) { box.append(cutoutEl("strong", "cutout-error", r.error)); return; }
    box.append(cutoutEl("strong", "", `${r.lines} lines · about ${r.estimated_seconds} s of video`));
    r.speakers.forEach((sp) => box.append(cutoutEl("div", "", `${sp.name}: ${sp.lines} line${sp.lines === 1 ? "" : "s"} · voice ${sp.voice}${sp.narrator ? " (narrator)" : ` · ${sp.character}`}`)));
    r.warnings.forEach((w) => box.append(cutoutEl("div", "cutout-error", `⚠ ${w}`)));
  } catch (error) {
    box.textContent = error.message;
  }
}

async function cutoutOpen() {
  cutoutUpdateCounts();
  cutoutLoadOptions().catch(() => {});
  try {
    const state = await api("/cutout-tales/status");
    const box = $("cutoutProblems");
    box.classList.toggle("hidden", state.ready);
    box.replaceChildren();
    if (!state.ready) {
      box.append(cutoutEl("strong", "", "Setup needed on the server"));
      state.problems.forEach((problem) => box.append(cutoutEl("p", "small", problem)));
    }
    $("cutoutSubmit").disabled = !state.ready;
    cutoutSetStatus(state.ready ? "Ready" : "Setup needed", !state.ready);
  } catch (error) {
    cutoutSetStatus(error.message, true);
  }
  await cutoutLoadJobs();
}

function cutoutJobCard(job) {
  const card = cutoutEl("article", `cutout-job cutout-${job.status}`);
  const head = cutoutEl("div", "cutout-job-head");
  head.append(cutoutEl("strong", "", job.title));
  head.append(cutoutEl("span", "story-status", job.status === "running" ? `${job.stage} · ${job.progress}%` : job.status));
  card.append(head);
  const meta = [new Date(job.created_at).toLocaleString()];
  if (job.duration) meta.push(`${Math.round(job.duration)} s`);
  meta.push(job.orientation === "landscape" ? "16:9" : "9:16");
  if (job.speakers && job.speakers.length) meta.push(job.speakers.map((who) => `${who.name} (${who.voice})`).join(", "));
  if (job.planner) meta.push(job.planner === "hand-crafted" ? "hand-crafted shots" : job.planner === "llm" ? "AI-planned shots" : job.planner === "mixed" ? "AI + simple shots" : "simple shots");
  card.append(cutoutEl("div", "muted tiny", meta.join(" · ")));
  if (job.status === "running" || job.status === "queued") {
    const bar = cutoutEl("div", "cutout-bar");
    const fill = cutoutEl("i");
    fill.style.width = `${Math.max(3, job.progress)}%`;
    bar.append(fill);
    card.append(bar);
  }
  if (job.error) card.append(cutoutEl("p", "small cutout-error", job.error));
  if (job.has_video) {
    const video = document.createElement("video");
    video.controls = true;
    video.preload = "metadata";
    video.src = `${API}/cutout-tales/jobs/${job.id}/video`;
    if (job.has_preview) video.poster = `${API}/cutout-tales/jobs/${job.id}/preview`;
    card.append(video);
  }
  const actions = cutoutEl("div", "cutout-job-actions");
  if (job.has_video) {
    const download = cutoutEl("a", "secondary-button", "Download MP4");
    download.href = `${API}/cutout-tales/jobs/${job.id}/video`;
    download.setAttribute("download", "");
    actions.append(download);
  }
  if (job.has_preview) {
    const sheet = cutoutEl("a", "text-button", "Shot sheet");
    sheet.href = `${API}/cutout-tales/jobs/${job.id}/preview`;
    sheet.target = "_blank";
    sheet.rel = "noopener";
    actions.append(sheet);
  }
  if (job.status !== "running" && job.status !== "queued") {
    const remove = cutoutEl("button", "text-button", "Delete");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      if (!confirm(`Delete "${job.title}" and its files?`)) return;
      try {
        await api(`/cutout-tales/jobs/${job.id}`, { method: "DELETE" });
        await cutoutLoadJobs();
      } catch (error) {
        toast(error.message);
      }
    });
    actions.append(remove);
  }
  card.append(actions);
  return card;
}

async function cutoutLoadJobs() {
  clearTimeout(cutoutPollTimer);
  try {
    const jobs = await api("/cutout-tales/jobs");
    const list = $("cutoutJobs");
    const playing = [...list.querySelectorAll("video")].some((video) => !video.paused);
    if (!playing) {
      list.replaceChildren(...(jobs.length ? jobs.map(cutoutJobCard) : [cutoutEl("div", "empty-state", "No videos yet.")]));
    }
    const active = jobs.some((job) => job.status === "running" || job.status === "queued");
    if (active && !$("cutoutTalesView").classList.contains("hidden")) {
      cutoutPollTimer = setTimeout(cutoutLoadJobs, 5000);
    }
  } catch (error) {
    cutoutSetStatus(error.message, true);
  }
}

$("cutoutScript").addEventListener("input", cutoutUpdateCounts);
$("cutoutSpeed").addEventListener("input", cutoutUpdateCounts);
$("cutoutRefresh").addEventListener("click", cutoutLoadJobs);
async function cutoutSubmit(template) {
  if (cutoutBusy) return;
  const title = $("cutoutTitle").value.trim();
  const script = $("cutoutScript").value.trim();
  if (!template && (!title || script.length < 20)) {
    toast("Add a title and a script of at least 20 characters, or try the premade video.");
    return;
  }
  cutoutBusy = true;
  $("cutoutSubmit").disabled = true;
  $("cutoutVault").disabled = true;
  try {
    await api("/cutout-tales/jobs", {
      method: "POST",
      body: JSON.stringify({
        title: template ? "The Vault" : title,
        script: template ? "" : script,
        template: template || null,
        speed: Number($("cutoutSpeed").value),
        use_llm: $("cutoutUseLlm").checked,
        music: $("cutoutMusic").value,
        orientation: $("cutoutOrientation").value,
        ending: $("cutoutEnding").value,
      }),
    });
    toast("Video queued. It renders in the background.");
    await cutoutLoadJobs();
  } catch (error) {
    toast(error.message);
  } finally {
    cutoutBusy = false;
    $("cutoutSubmit").disabled = false;
    $("cutoutVault").disabled = false;
  }
}

$("cutoutForm").addEventListener("submit", (event) => {
  event.preventDefault();
  cutoutSubmit(null);
});
$("cutoutVault").addEventListener("click", () => cutoutSubmit("vault"));
$("cutoutCheckBtn").addEventListener("click", cutoutCheckScript);
$("cutoutScript").addEventListener("input", () => $("cutoutCheck").classList.add("hidden"));
$("cpLength").addEventListener("input", () => { $("cpLengthValue").textContent = `${$("cpLength").value} s`; });
$("cpChars").addEventListener("input", () => { $("cpCharsValue").textContent = $("cpChars").value; });
$("cpBuild").addEventListener("click", async () => {
  try {
    const out = $("cpOutput");
    out.value = cutoutBuildPrompt(await cutoutLoadOptions());
    out.classList.remove("hidden");
    $("cpCopy").disabled = false;
  } catch (error) {
    toast(error.message);
  }
});
$("cpCopy").addEventListener("click", async () => {
  const out = $("cpOutput");
  try { await navigator.clipboard.writeText(out.value); toast("Prompt copied."); }
  catch { out.select(); toast("Press Ctrl/Cmd+C to copy."); }
});
