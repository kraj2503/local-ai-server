
const API = "/pwa";

const $ = (id) => document.getElementById(id);

let notifications = [];
let serviceWorkerRegistration = null;
let deferredInstallPrompt = null;
let refreshInterval = null;

function toast(message) {
  const element = $("toast");
  element.textContent = message;
  element.classList.add("show");
  setTimeout(() => element.classList.remove("show"), 2800);
}

function setConnection(online, label) {
  const element = $("connectionStatus");
  element.classList.toggle("offline", !online);
  element.innerHTML = `<i></i> ${label}`;
}

async function api(path, options = {}) {
  const response = await fetch(`${API}${path}`, {
    credentials: "same-origin",
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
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
}

function showPairing() {
  $("pairingView").classList.remove("hidden");
  $("appView").classList.add("hidden");
  setConnection(false, "Not paired");

  if (refreshInterval) {
    clearInterval(refreshInterval);
    refreshInterval = null;
  }
}

function showApp() {
  $("pairingView").classList.add("hidden");
  $("appView").classList.remove("hidden");
  setConnection(true, "Connected");
}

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
      body: JSON.stringify({ pairing_code: pairingCode }),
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
      readButton.addEventListener("click", () => markAsRead(item.id));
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
    if (item) item.read_at = new Date().toISOString();

    renderNotifications();
  } catch (err) {
    toast(err.message);
  }
}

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
    button.onclick = () => enablePush(config.vapid_public_key);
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

async function initializeApp() {
  showApp();

  await loadNotifications();
  await setupPush();

  if (refreshInterval) clearInterval(refreshInterval);
  refreshInterval = setInterval(() => {
    if (document.visibilityState === "visible") {
      loadNotifications();
    }
  }, 30000);
}

$("refreshButton").addEventListener("click", loadNotifications);

$("logoutButton").addEventListener("click", async () => {
  try {
    await api("/auth/logout", { method: "POST" });
    showPairing();
    $("pairingCode").value = "";
    toast("Device disconnected.");
  } catch (err) {
    toast(err.message);
  }
});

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
