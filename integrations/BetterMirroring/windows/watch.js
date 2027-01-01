"use strict";

// Each pane owns a separate decoder, socket, input queue, gesture state and
// set of dialogs. Switching views never reopens either AirPlay connection.
function createPane(slot) {
  const host = element("pane"+slot);
  const root = host.attachShadow({mode:"open"});
  root.append(document.querySelector("style").cloneNode(true), element("preview").content.cloneNode(true));
  const byId = id => root.getElementById(id);
  const screenView = byId("video");
  const ctx = screenView.getContext("2d", {alpha:false, desynchronized:true});
  const listeners = new AbortController();
  const {signal} = listeners;
  byId("add").onclick = addPhone;
  byId("devices").onclick = openDevices;
  byId("savePhone").onclick = () => savePhone(slot, host.ownerDocument);
  byId("openTile").onclick = () => showLayout(slot);
  byId("popOut").onclick = () => popOut(slot);
  byId("dock").onclick = () => returnPhone(slot);
  const isMain = () => host.ownerDocument === document;
  const inGrid = () => isMain() && layout === "grid";
  host.addEventListener("focusin", () => { if (isMain()) selected = slot; });
  let socket, decoder, codec, pairingCode, retryTimer, staleTimer;
  let waitingForKey = true;
  let displayed = false;
  let statsTimer, drawn = 0, decodeErrors = 0;
  const dialog = byId("control");
  const settings = byId("settings");
  const details = byId("details");
  let phase = "opening", offer, pendingStart = false;
  let queuedStart, afterStop, targets = [], choosing = false;
  let viewed = false, verified = false;
  let link = "starting", grant, enabling = false, finger, inFlight, ackTimer, fitTimer;
  let pendingHome, homeTimer;
  const homeClickMs = 450;
  const queue = [];

  function send(event) {
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(event));
    else if (editor.open) deviceState({deviceError:"This tab is disconnected. Reopen Phone Harness."});
  }

  const active = () => phase === "starting" || phase === "ready";

  // A saved target is only a reconnect request. Input still needs a fresh
  // confirmation with the live picture and its matching Bluetooth device.
  const savedTarget = byId("savedTarget");
  function targetHint() {
    byId("emptyLabel").textContent = savedTarget.value
      ? "Saved target · " + savedTarget.selectedOptions[0].text : "No active session";
    byId("savedHint").textContent = savedTarget.value
      ? "Confirm this phone once its picture is live."
      : "You can choose a phone after connecting.";
  }
  function savedOptions() {
    const choice = savedTarget.value;
    savedTarget.replaceChildren(new Option("Choose later", ""));
    for (const item of savedPhones) {
      if (!item.control) continue;
      const option = new Option(item.name + (item.slot ? " · In use" : ""), item.id);
      option.disabled = !!item.slot;
      savedTarget.add(option);
      if (!option.disabled && item.id === choice) savedTarget.value = choice;
    }
    savedTarget.add(new Option("Devices…", "devices"));
    targetHint();
  }
  savedTarget.onchange = () => {
    if (savedTarget.value === "devices") {
      savedTarget.value = "";
      openDevices();
    }
    targetHint();
  };

  function highlight() {
    host.classList.toggle("focused", !!grant && root.activeElement === screenView);
  }
  screenView.onfocus = screenView.onblur = highlight;

  function updateCard() {
    const available = phase === "idle" || phase === "ended" || phase === "error";
    byId("emptyTile").hidden = phase !== "idle";
    byId("subtitle").hidden = !["idle","starting","ready"].includes(phase);
    byId("setupTarget").hidden = !available;
    byId("savePhone").hidden = !displayed || !!profileFor(slot);
    element("tab"+slot).querySelector(".tabPhone").classList.toggle("on", displayed);
    host.classList.toggle("controlled", !!grant);
    highlight();
    byId("tileText").textContent = displayed ? (grant ? "Control on" : "View only") :
      phase === "idle" ? phoneName(slot) : byId("status").textContent;
    const area = phase === "ready" && !displayed && !byId("steps").hidden
      ? byId("receiverActions") : root.querySelector("footer");
    if (byId("actions").parentNode !== area) area.append(byId("actions"));
  }

  // Fit once at launch and on picture size changes. The footer never overlays
  // the phone's bottom edge, even when a short desktop needs side margins.
  function fit(width, height) {
    clearTimeout(fitTimer);
    // Detached windows keep the user's size and monitor, even across rotation.
    if (!isMain() || document.fullscreenElement || host.hidden || (inGrid() && slot !== selected)) return;
    const borderX = Math.max(0, outerWidth - innerWidth);
    const borderY = Math.max(0, outerHeight - innerHeight);
    const maxW = screen.availWidth - borderX - 22;
    const maxH = screen.availHeight - borderY - 22;
    const footer = root.querySelector("footer").offsetHeight + element("views").offsetHeight;
    if (maxW <= 0 || maxH <= footer) return;
    let w = Math.min(414, maxW), h = Math.min(842, maxH);
    if (layout === "grid") {
      w = Math.min(422 * Math.min(phones.size, 3), maxW);
      h = Math.min(922, maxH);
    } else if (width && height) {
      const scale = Math.min((maxH - footer) / height, maxW / width);
      w = Math.min(maxW, Math.max(382, Math.round(width * scale)));
      h = Math.round(height * scale) + footer;
    }
    w += borderX;
    h += borderY;
    window.resizeTo(w, h);
    window.moveTo(screen.availLeft + Math.round((screen.availWidth - w) / 2),
                  screen.availTop + Math.round((screen.availHeight - h) / 2));
    fitTimer = setTimeout(() => {
      if (width && socket?.readyState === WebSocket.OPEN && active() &&
          Math.abs(innerWidth + borderX - w) <= 2) socket.send("fitted");
    }, 350);
  }

  const bluetooth = {
    ambiguous:"Multiple devices", in_use:"In use by other phone",
    saved_offline:"Saved target offline",
    starting:"Starting…", waiting:"Waiting for pairing", touch:"Waiting for touch",
    changed:"Device changed", unavailable:"Unavailable", video:"Connected",
    portrait:"Connected", ready:"Connected"
  };
  function updateSession() {
    const running = active();
    if (displayed) viewed = true;
    if (grant) verified = true;
    byId("actions").hidden = byId("detailsButton").hidden = byId("stop").hidden = !running;
    let status = {opening:"Opening…", starting:"Starting…", ready:"Waiting for iPhone",
                  stopping:"Stopping…", error:"Session unavailable", closed:"Preview closed"}[phase];
    const paired = ["ready","portrait","video"].includes(link);
    if (displayed) status = grant ? "Control on" : link === "ready" ? "Live · Input ready" : "Live · View only";
    byId("status").textContent = status || "No active session";
    updateCard();
    updateBar();
    renderDirectory();
    if (!running) return;
    const action = byId("action");
    action.textContent = grant ? "Stop Control" : displayed && link === "ready" ? "Enable Control" :
      link === "ambiguous" || paired ? "Choose Phone" :
      ["unavailable","changed","in_use","saved_offline"].includes(link) ? "Control Help" : "Pair for Control";
    action.disabled = enabling || link === "starting";
    action.classList.toggle("primary", !grant && displayed && link === "ready");
    byId("home").hidden = !grant;
    byId("tip").hidden = !!grant;
    byId("tip").textContent = {
      ambiguous:"Select a Bluetooth target", in_use:"Connect another iPhone",
      saved_offline:"Reconnect the saved iPhone",
      starting:"Starting Bluetooth…", waiting:"Bluetooth is optional", touch:"Reconnect Bluetooth",
      video:"Bluetooth connected", changed:"Device changed", unavailable:"Bluetooth unavailable",
      portrait:"Rotate iPhone to portrait", ready:displayed ? "Use the same iPhone for both links." : "Bluetooth connected"
    }[link];
    byId("receiverName").textContent = byId("name").textContent || "Starting…";
    byId("picture").textContent = displayed ? screenView.width + " × " + screenView.height : "Waiting for iPhone";
    byId("bluetooth").textContent = bluetooth[link];
  }

  function showTab(tab) {
    for (const item of settings.querySelectorAll('[role="tab"]')) {
      const selected = item === tab;
      item.tabIndex = selected ? 0 : -1;
      item.setAttribute("aria-selected", String(selected));
      byId(item.getAttribute("aria-controls")).hidden = !selected;
    }
  }
  for (const tab of settings.querySelectorAll('[role="tab"]')) {
    tab.onclick = () => showTab(tab);
    tab.onkeydown = ev => {
      if (!["ArrowLeft","ArrowRight","Home","End"].includes(ev.key)) return;
      ev.preventDefault();
      const next = ev.key === "Home" || (ev.key !== "End" && tab.id === "setupTab")
        ? byId("prefsTab") : byId("setupTab");
      showTab(next);
      next.focus();
    };
  }
  function openSettings(setup = false) {
    release();
    hideCode();
    dialog.close();
    details.close();
    showTab(byId(setup ? "setupTab" : "prefsTab"));
    settings.showModal();
    byId("setup").scrollTop = 0;
  }
  byId("gearButton").onclick = () => openSettings();
  byId("hint").onclick = byId("guide").onclick = () => openSettings(true);
  byId("done").onclick = () => settings.close();
  byId("detailsButton").onclick = () => {
    release();
    hideCode();
    details.showModal();
  };
  function applySettings() {
    const theme = settings.querySelector('input[name="theme"]:checked').value;
    document.documentElement.style.colorScheme = theme === "system" ? "light dark" : theme;
    return theme;
  }
  settings.onchange = () => {
    const theme = applySettings();
    for (const phone of phones.values()) phone.theme(theme);
    byId("unsaved").hidden = true;
    send({type:"preferences", theme});
  };

  byId("home").onclick = () => {
    if (grant && finger == null) {
      screenView.focus({preventScroll:true});
      input({type:"home"});
    }
  };
  byId("action").onclick = () => {
    if (!grant) return askControl();
    release(false);
    send({type:"unbind"});
  };

  function renderTargets() {
    const picker = byId("target"), search = byId("findTarget");
    const term = search.value.trim().toLowerCase();
    search.hidden = targets.length < 3 && !term;
    picker.replaceChildren();
    const placeholder = new Option(targets.length ? "Choose a phone…" : "No connected phones", "");
    placeholder.disabled = true;
    picker.add(placeholder);
    let value = "";
    for (const item of targets) {
      const name = item.name + " · " + item.code;
      if (!name.toLowerCase().includes(term)) continue;
      const option = new Option(name + (item.blocked ? " — " + item.blocked : ""), item.value);
      option.disabled = !!item.blocked;
      picker.add(option);
      if (item.selected && !item.blocked && link !== "changed") value = item.value;
    }
    picker.value = value;
    if (targets.length && picker.length === 1) placeholder.text = "No matching phones";
    picker.disabled = !targets.length || choosing || enabling;
    byId("targetNote").textContent = "Receiver: " + (byId("name").textContent || "Starting…");
  }

  byId("findTarget").oninput = () => { renderTargets(); promptText(); };
  byId("target").onchange = () => {
    choosing = true;
    byId("targetError").textContent = "";
    byId("target").disabled = true;
    promptText();
    send({type:"target", value:byId("target").value});
  };
  byId("refreshTargets").onclick = () => {
    byId("targetError").textContent = "";
    send({type:"targets"});
  };

  function promptText() {
    const pc = byId("pc").textContent;
    const tips = {
      ambiguous:"Choose the iPhone shown in this tab. If the names look alike, connect one at a time and save each with a unique name.",
      saved_offline:"Connect the saved phone to " + pc + " in Bluetooth settings. You can keep watching without control.",
      in_use:"The connected iPhone is assigned to the other session. Connect this iPhone to " + pc + " in Bluetooth settings. Each phone needs its own connection.",
      starting: "Starting Bluetooth…",
      waiting: "On this iPhone, open Settings → Bluetooth and connect to " + pc + ".",
      touch: "Waiting for touch. Reconnect to " + pc + " in Bluetooth settings.",
      changed: "The connection changed. Check the Bluetooth target and choose the correct iPhone again.",
      unavailable: "Bluetooth is unavailable. Check Bluetooth on this PC and reopen the preview.",
      video: "Waiting for the live picture. Keep your iPhone unlocked.",
      portrait: "Hold your iPhone upright for touch control.",
      ready: (phones.size > 1 ? "Check that the iPhone shown in this pane is the one you connected to " :
        "Confirm this is the same iPhone connected to ") + pc +
        " over Bluetooth. Keep it upright with Accessibility → Zoom on at 1×. Esc stops control."
    };
    const canEnable = displayed && link === "ready" && offer && !choosing && byId("target").value;
    byId("question").textContent = canEnable ? "Control " + phoneName(slot) + "?" : "Connect for control";
    byId("help").textContent = !displayed && link === "ready" ? tips.video : tips[link] || tips.waiting;
    byId("enable").hidden = !canEnable;
    byId("enable").disabled = !canEnable || enabling;
    byId("cancel").textContent = displayed ? "View only" : "Done";
  }

  function askControl() {
    if (!active() || grant || enabling || dialog.open) return;
    byId("findTarget").value = "";
    byId("targetError").textContent = "";
    renderTargets();
    promptText();
    dialog.showModal();
    send({type:"targets"});
  }

  function release(notify = true) {
    const wasActive = grant || enabling;
    clearTimeout(ackTimer);
    clearTimeout(homeTimer);
    pendingHome = null;
    queue.length = 0;
    inFlight = grant = null;
    enabling = false;
    if (finger != null && screenView.hasPointerCapture(finger)) screenView.releasePointerCapture(finger);
    finger = null;
    screenView.classList.remove("live");
    screenView.setAttribute("aria-label", "Live iPhone screen. Click or press Enter for control.");
    if (notify && wasActive) send({type:"release"});
    if (wasActive) updateSession();
  }

  byId("enable").onclick = () => {
    if (!displayed || link !== "ready" || enabling || !dialog.open || choosing || !byId("target").value) return;
    enabling = true;
    promptText();
    updateSession();
    send({type:"enable", width:screenView.width, height:screenView.height, offer});
  };
  byId("cancel").onclick = () => { release(); dialog.close(); };
  dialog.oncancel = () => release();

  function controlState(data) {
    choosing = false;
    offer = data.offer;
    link = data.control;
    if (data.grant && enabling && displayed && dialog.open && host.ownerDocument.hasFocus()) {
      grant = data.grant;
      enabling = false;
      dialog.close();
      screenView.focus({preventScroll:true});
      screenView.classList.add("live");
      screenView.setAttribute("aria-label","iPhone control enabled. Press Escape to stop.");
    } else {
      const failed = enabling && link === "ready";
      release(false);
      if (data.grant) send({type:"release"});
      renderTargets();
      promptText();
      if (failed) byId("help").textContent = "The picture changed. Check the iPhone and try again.";
    }
    updateSession();
  }

  // Keep one report in flight. Only replace consecutive motion samples, never
  // a down, an up, or a keystroke. Unsent input is discarded on focus loss.
  function flush() {
    if (inFlight || !queue.length || !grant) return;
    inFlight = queue.shift();
    send({...inFlight, grant});
    ackTimer = setTimeout(() => release(), 2200);
  }
  function input(event) {
    if (!grant || !displayed || host.hidden || !host.ownerDocument.hasFocus()) return;
    if (event.phase === "move" && queue.at(-1)?.phase === "move") queue.pop();
    if (queue.length >= 24) return release();
    queue.push(event);
    flush();
  }
  function touch(ev, phase) {
    const rect = screenView.getBoundingClientRect();
    const {width, height} = screenView;
    const scale = Math.min(rect.width / width, rect.height / height);
    if (!scale) return;
    const x = (ev.clientX - rect.left - (rect.width - width * scale) / 2) / scale;
    const y = (ev.clientY - rect.top - (rect.height - height * scale) / 2) / scale;
    if (phase === "down" && (x < 0 || x >= width || y < 0 || y >= height)) return;
    return {type:"touch",phase,width,height,
            x:Math.max(0, Math.min(width-1, x)),y:Math.max(0, Math.min(height-1, y))};
  }

  // Only defer the first contact in the Home bar area. A quick click sends
  // Home on release, while movement or a long hold starts a real touch.
  function startContact(point, time) {
    const {x, y, width, height} = point;
    if (y < height * .975 || Math.abs(x - width / 2) > width * .22) {
      return input(point);
    }
    pendingHome = {start:point, time};
    homeTimer = setTimeout(() => {
      pendingHome = null;
      input(point);
    }, homeClickMs);
  }

  function continueContact(point, time) {
    if (!point) return release();
    if (pendingHome) {
      const {start, time:began} = pendingHome;
      const dx = Math.abs(point.x - start.x);
      const up = start.y - point.y;
      const threshold = start.height * .006;
      const stationary = Math.max(dx, Math.abs(up)) < threshold;
      if (point.phase === "move" && stationary) return;
      clearTimeout(homeTimer);
      pendingHome = null;
      if (point.phase === "up" && stationary && time - began < homeClickMs) {
        return input({type:"home"});
      }
      // iOS expects a manual upward swipe to begin at the bottom edge.
      if (up >= threshold && up > 1.25 * dx) start.y = start.height - 1;
      input(start);
    }
    input(point);
  }

  screenView.onpointerdown = ev => {
    if (ev.button !== 0 || !ev.isPrimary || finger != null) return;
    const point = touch(ev, "down");
    if (!point) return;
    // A canvas can retain focus when another tab opens. In that case the
    // browser doesn't fire focusin again on the next click.
    if (isMain()) selected = slot;
    screenView.focus({preventScroll:true});
    if (!grant) return;
    ev.preventDefault();
    finger = ev.pointerId;
    screenView.setPointerCapture(finger);
    startContact(point, ev.timeStamp);
  };
  function openPreview() {
    if (inGrid()) showLayout(slot);
    else askControl();
  }
  screenView.onclick = ev => { if (!grant && touch(ev, "down")) openPreview(); };
  screenView.onpointermove = ev => {
    if (ev.pointerId === finger) continueContact(touch(ev,"move"), ev.timeStamp);
  };
  screenView.onpointerup = ev => {
    if (ev.pointerId !== finger) return;
    finger = null;
    continueContact(touch(ev,"up"), ev.timeStamp);
  };
  screenView.onpointercancel = screenView.onlostpointercapture = ev => {
    if (ev.pointerId === finger) release();
  };
  screenView.oncontextmenu = ev => ev.preventDefault();
  const keys = new Set(["Enter","Backspace","Delete","ArrowUp","ArrowDown","ArrowLeft",
                        "ArrowRight","Home","End","PageUp","PageDown"]);
  screenView.onkeydown = ev => {
    if (ev.isComposing || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (!grant) {
      if (ev.key === "Enter" && !ev.repeat) { ev.preventDefault(); openPreview(); }
      return;
    }
    if (ev.key === "Escape" || ev.key === "Tab") { release(); return; }
    if (!keys.has(ev.key) && !/^[ -~]$/.test(ev.key)) return;
    ev.preventDefault();
    if (finger == null) input({type:"key", key:ev.key, modifiers:ev.shiftKey && keys.has(ev.key) ? 2 : 0});
  };
  function blur(view) {
    if (view && view !== host.ownerDocument.defaultView) return;
    hideCode();
    if (!view || finger != null || inFlight || enabling || pendingHome) release();
  }

  function prepareMove() {
    blur(host.ownerDocument.defaultView);
    dialog.close();
    settings.close();
    details.close();
    clearTimeout(fitTimer);
  }

  function exitFullscreen() {
    const doc = host.ownerDocument;
    if (doc.fullscreenElement) doc.exitFullscreen().catch(()=>{});
  }

  function hideCode() {
    byId("pin").hidden = true;
    byId("pin").textContent = "";
    byId("codeButton").setAttribute("aria-expanded", "false");
    byId("codeButton").textContent = "Show AirPlay code";
  }
  byId("codeButton").onclick = () => {
    if (!pairingCode || !byId("pin").hidden) return hideCode();
    byId("pin").textContent = pairingCode;
    byId("pin").hidden = false;
    byId("codeButton").setAttribute("aria-expanded", "true");
    byId("codeButton").textContent = "Hide AirPlay code";
  };

  function resetVideo() {
    clearInterval(statsTimer);
    drawn = decodeErrors = 0;
    release(false);
    dialog.close();
    clearTimeout(fitTimer);
    clearTimeout(staleTimer);
    if (decoder && decoder.state !== "closed") decoder.close();
    decoder = codec = null;
    waitingForKey = true;
    displayed = false;
    screenView.hidden = true;
    screenView.width = screenView.height = 1;
    exitFullscreen();
  }
  function receiverName(name) {
    byId("name").textContent = name;
    byId("guideName").textContent = name || "Phone Harness with your PC name";
    byId("receiverArt").textContent = name.length > 20 ? name.slice(0,19) + "…" : name || "Phone Harness PC";
  }

  function message(next, title = "Phone Harness", text = "") {
    const wasLive = displayed;
    phase = next;
    pendingStart = false;
    offer = null;
    resetVideo();
    details.close();
    pairingCode = "";
    hideCode();
    receiverName("");
    byId("waiting").hidden = false;
    byId("heading").textContent = title;
    byId("info").textContent = text;
    byId("info").hidden = !text;
    byId("steps").hidden = true;
    const retry = next === "ended" || next === "error";
    byId("again").hidden = next === "closed";
    byId("again").disabled = !retry && next !== "idle";
    byId("startLabel").textContent = retry ? "Start Again" :
      next === "stopping" ? "Stopping…" : next === "starting" ? "Starting…" : "Connect iPhone";
    byId("startIcon").setAttribute("href", retry ? "#restart" : "#arrow");
    byId("gearButton").disabled = next === "closed";
    byId("devices").disabled = next === "closed";
    byId("add").disabled = next === "closed";
    updateSession();
    if (wasLive || next === "idle") fit();
    if (afterStop && !active() && phase !== "stopping") {
      queueMicrotask(afterStop);
      afterStop = null;
    }
  }

  function state(data) {
    if (data.devices || data.deviceError) deviceState(data);
    if (data.startRejected) {
      message("error", "Unable to reconnect", data.deviceError);
      return;
    }
    if (data.unsaved) {
      byId("unsaved").hidden = false;
      return;
    }
    if (phase === "stopping" && (!data.state || ["starting","ready"].includes(data.state))) return;
    if (data.targets) targets = data.targets;
    if (data.targetError) byId("targetError").textContent = data.targetError;
    if (data.control) return controlState(data);
    if (data.targets && dialog.open) { renderTargets(); promptText(); }
    if (data.ack) {
      if (grant === data.ack) {
        clearTimeout(ackTimer);
        inFlight = null;
        flush();
      }
      return;
    }
    if (!data.state) return;
    switch (data.state) {
      case "idle":
        byId("pc").textContent = byId("pcArt").textContent = byId("guidePc").textContent = data.pc;
        for (const input of settings.querySelectorAll("input")) input.checked = input.value === data[input.name];
        applySettings();
        message("idle");
        if (queuedStart) start(queuedStart.id);
        break;
      case "starting":
        verified = viewed = false;
        savedTarget.value = "";
        targetHint();
        targets = [];
        choosing = false;
        link = "starting";
        message("starting");
        if (afterStop) byId("stop").click();
        break;
      case "ready":
        phase = "ready";
        byId("again").hidden = true;
        byId("steps").hidden = false;
        receiverName(data.name);
        pairingCode = data.pin;
        updateSession();
        if (dialog.open) { renderTargets(); promptText(); }
        if (data.stats) {
          statsTimer = setInterval(() => {
            if (drawn || decodeErrors) send({type:"stats", drawn, errors:decodeErrors});
          }, 3000);
        }
        break;
      case "stopping":
        message("stopping", "Disconnecting…");
        break;
      case "ended":
        message("ended", "Preview ended", "Mirroring and control are off.");
        break;
      case "control_lost":
      case "video_lost":
      case "disconnected":
        message("error", "AirPlay disconnected", "Start again and reconnect from Screen Mirroring on your iPhone.");
        break;
      case "startup_timeout":
        message("error", "Receiver took too long", "Check Wi-Fi on this PC and try again.");
        break;
      case "no_video":
        message("error", "No video received", "Check that both devices are on the same Wi-Fi, then try again.");
        break;
      case "unavailable":
        message("error", "Receiver unavailable", "Check your Wi-Fi and close any other AirPlay receiver on this PC.");
        break;
      default:
        message("error", "Preview interrupted", "Stop Screen Mirroring on your iPhone, then try again.");
    }
  }
  function draw(frame) {
    try {
      if (screenView.width !== frame.displayWidth || screenView.height !== frame.displayHeight) {
        release();
        screenView.width = frame.displayWidth;
        screenView.height = frame.displayHeight;
        if (displayed) {
          updateSession();
          fit(screenView.width,screenView.height);
        }
      }
      ctx.drawImage(frame, 0, 0);
      drawn++;
      if (!displayed) {
        displayed = true;
        pairingCode = "";
        hideCode();
        byId("waiting").hidden = true;
        screenView.hidden = false;
        updateSession();
        fit(screenView.width, screenView.height);
        if (dialog.open) promptText();
        if (socket.readyState === WebSocket.OPEN) socket.send("displayed");
      }
      clearTimeout(staleTimer);
      // Static iPhone screens can legitimately go quiet for a full minute.
      staleTimer = setTimeout(() => {
        release();
        if (socket.readyState === WebSocket.OPEN) socket.send("stale");
        dialog.close();
        displayed = false;
        screenView.hidden = true;
        screenView.width = screenView.height = 1;
        exitFullscreen();
        byId("waiting").hidden = false;
        byId("steps").hidden = true;
        updateSession();
        byId("heading").textContent = "Waiting for video";
        byId("info").textContent = "Unlock your iPhone and check Screen Mirroring.";
        byId("info").hidden = false;
      }, 75000);
    } finally { frame.close(); }
  }

  // The public receiver delivers complete Annex B frames with a keyframe flag.
  function profile(bytes) {
    for (let i=2; i+4<bytes.length; i++) {
      if (bytes[i]===1 && bytes[i-1]===0 && bytes[i-2]===0 && (bytes[i+1]&31)===7) {
        return "avc1." + Array.from(bytes.subarray(i+2,i+5), b=>b.toString(16).padStart(2,"0")).join("");
      }
    }
    return codec || "avc1.42e01f";
  }
  function decodeError() {
    decodeErrors++;
    release();
    decoder = null;
    waitingForKey = true;
    if (!displayed) byId("heading").textContent = "Waiting for a video frame";
  }
  function video(buffer) {
    if (buffer.byteLength < 2) return;
    const key = new Uint8Array(buffer)[0] === 1;
    if (waitingForKey && !key) return;
    const bytes = new Uint8Array(buffer,1);
    try {
      if (key) {
        const next = profile(bytes);
        if (!decoder || codec !== next) {
          if (decoder && decoder.state !== "closed") decoder.close();
          codec = next;
          decoder = new VideoDecoder({output:draw, error:decodeError});
          decoder.configure({codec, optimizeForLatency:true});
        }
        waitingForKey = false;
      }
      if (decoder.decodeQueueSize > 20 && !key) {
        waitingForKey = true;
        return;
      }
      decoder.decode(new EncodedVideoChunk({type:key?"key":"delta", timestamp:Math.round(performance.now()*1000),data:bytes}));
    } catch {
      if (decoder && decoder.state !== "closed") decoder.close();
      decodeError();
    }
  }
  function connect(attempt=0) {
    socket = new WebSocket("ws://"+location.host+"/video"+(slot === 1 ? "" : "/"+slot));
    socket.binaryType = "arraybuffer";
    socket.onopen = () => socket.send(ticket);
    socket.onmessage = ({data}) => {
      if (typeof data === "string") state(JSON.parse(data));
      else if (phase === "ready") video(data);
    };
    socket.onclose = ev => {
      if (ev.code===1008 && attempt<5) {
        retryTimer = setTimeout(()=>connect(attempt+1),350);
        return;
      }
      settings.close();
      message("closed", "Preview closed", "Reopen Phone Harness to start again.");
      if (phones.size === 1) sessionStorage.removeItem("watch");
    };
  }
  function start(id) {
    if (phase === "opening") {
      queuedStart = {id};
      return;
    }
    queuedStart = null;
    if (socket?.readyState === WebSocket.OPEN && !byId("again").disabled) {
      byId("again").disabled = true;
      pendingStart = true;
      updateSession();
      if (id) send({type:"start", id});
      else socket.send("start");
    }
  }
  byId("again").onclick = () => start(savedTarget.value);
  byId("stop").onclick = () => {
    if (socket?.readyState === WebSocket.OPEN && active()) {
      release();
      message("stopping");
      socket.send("stop");
    }
  };
  function dispose() {
    listeners.abort();
    clearTimeout(retryTimer);
    release();
    if (socket) {
      socket.onmessage = socket.onclose = socket.onopen = null;
      socket.close();
    }
    resetVideo();
  }
  window.addEventListener("pagehide", dispose, {signal});
  if (!ticket) message("closed", "Open Phone Harness from its shortcut");
  else if (!window.VideoDecoder) message("closed", "Video unavailable", "This browser cannot decode the live stream.");
  else connect();

  return {
    send, start, dispose, blur, prepareMove,
    settings() {
      if (!byId("gearButton").disabled && !settings.open && !directory.open && !editor.open) openSettings();
    },
    rename(name) {
      byId("phoneLabel").textContent = byId("openTile").title = "Open " + name;
      byId("popName").textContent = name;
      byId("popOut").title = "Pop Out " + name;
      byId("popOut").setAttribute("aria-label", "Pop Out " + name);
      savedOptions();
      updateCard();
    },
    info() {
      const busy = !!queuedStart || pendingStart || active() || phase === "stopping";
      const viewing = displayed ? "Live" : phase === "ready" ? "Waiting" :
        phase === "stopping" ? "Stopping" : busy ? "Starting" : "Offline";
      const input = grant ? "On" : !active() ? "Off" : link === "ready" ? "Ready" :
        link === "saved_offline" ? "Offline" : link === "unavailable" ? "Unavailable" : "Off";
      return {busy, live:displayed, controlled:!!grant, viewed, verified, viewing, input,
              available:!busy && phase !== "opening" && phase !== "closed"};
    },
    stopThen(done) {
      if (phase === "opening" || !this.info().busy) return done();
      afterStop = done;
      if (active()) byId("stop").click();
    },
    show(visible) {
      if (!visible || finger != null) {
        hideCode();
        if (finger != null || inFlight || enabling) release();
      }
      host.hidden = !visible;
      host.classList.toggle("floating", !isMain());
      host.classList.toggle("side", inGrid());
      if (inGrid()) byId("tileTools").append(byId("popOut"));
      else byId("gearButton").before(byId("popOut"));
      if (!grant) screenView.setAttribute("aria-label", inGrid() ? "Open this iPhone" :
        "Live iPhone screen. Click or press Enter for control.");
    },
    toolbar(shown) { byId("devices").hidden = byId("add").hidden = shown; },
    fit: () => displayed ? fit(screenView.width, screenView.height) : fit(),
    focus() {
      if (displayed) screenView.focus({preventScroll:true});
      else if (inGrid()) byId("openTile").focus({preventScroll:true});
    },
    theme(value) {
      settings.querySelector('input[value="'+value+'"]').checked = true;
      host.ownerDocument.documentElement.style.colorScheme = document.documentElement.style.colorScheme;
    }
  };
}

mountPane(1);
