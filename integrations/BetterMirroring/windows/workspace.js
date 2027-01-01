"use strict";

const ticket = location.hash.slice(1) || sessionStorage.getItem("watch");
history.replaceState(null, "", "/");
if (ticket) sessionStorage.setItem("watch", ticket);
const element = id => document.getElementById(id);
const phones = new Map();
const popouts = new Map();
const directory = element("directory"), editor = element("editDevice");
let layout = 1, selected = 1;
let savedPhones = [];
const profileFor = slot => savedPhones.find(item => item.slot === slot);
const phoneName = slot => profileFor(slot)?.name || "iPhone " + slot;

function button(text, action, style = "") {
  const item = document.createElement("button");
  item.textContent = text;
  item.className = style;
  item.onclick = action;
  return item;
}

// Keep the original pane, decoder and socket in the main app. A pop-out
// borrows the pane's actual DOM nodes until it closes or returns to Grid.
let openingWindow = false, errorTimer, focusTimer;
function watchFocus(view, slot) {
  view.addEventListener("keydown", event => {
    if (event.ctrlKey && event.key === ",") {
      event.preventDefault();
      const number = slot || selected;
      if (slot || !popouts.has(number)) phones.get(number)?.settings();
    }
  });
  function loseFocus() {
    if (slot && popouts.get(slot)?.win !== view) return;
    // Always cancel a pending gesture immediately. For a switch between
    // our windows, allow the receiving window to take focus before deciding
    // whether to end the confirmed control sessions.
    for (const phone of phones.values()) phone.blur(view);
    const releaseAll = () => {
      for (const phone of phones.values()) phone.blur(null);
    };
    clearTimeout(focusTimer);
    if (!popouts.size && !openingWindow) return releaseAll();
    focusTimer = setTimeout(() => {
      if (document.hasFocus()) return;
      for (const entry of popouts.values()) {
        if (entry.host.ownerDocument.hasFocus()) return;
      }
      releaseAll();
    }, 120);
  }
  view.addEventListener("blur", loseFocus);
  const doc = view.document;
  doc.addEventListener("visibilitychange", () => {
    // Chrome also hides a closing pop-out before pagehide. Check focus
    // across the whole app instead of treating that as an external switch.
    if (doc.hidden) loseFocus();
  });
}
watchFocus(window);

function selectPhone(slot) {
  const entry = popouts.get(slot);
  if (!entry) return showLayout(slot);
  if (entry.win.closed) return returnPhone(slot);
  entry.win.focus();
  phones.get(slot).focus();
}

function popOut(slot) {
  if (popouts.has(slot)) return selectPhone(slot);
  const phone = phones.get(slot);
  const host = element("pane"+slot);
  const width = Math.min(414, screen.availWidth - 32);
  const height = Math.min(842, screen.availHeight - 100);
  const left = screen.availLeft + (popouts.size % 2 ? 12 : screen.availWidth - width - 28);
  const top = screen.availTop + Math.max(10, Math.round((screen.availHeight - height - 64) / 2));
  const parked = element("parkedPhone").content.firstElementChild.cloneNode(true);
  parked.id = host.id;
  parked.querySelector(".primary").onclick = () => selectPhone(slot);
  parked.querySelector(".text").onclick = () => returnPhone(slot);
  let win;
  openingWindow = true;
  clearTimeout(errorTimer);
  element("popError").textContent = "";
  try {
    win = window.open("", "_blank",
      "popup=yes,resizable=yes,width="+width+",height="+height+",left="+left+",top="+top);
    if (!win || win.closed) throw new Error("Window unavailable");
    win.opener = null;
    const doc = win.document;
    doc.documentElement.lang = document.documentElement.lang;
    doc.documentElement.style.colorScheme = document.documentElement.style.colorScheme;
    doc.head.append(document.querySelector("style").cloneNode(true),
                    document.querySelector('link[rel="icon"]').cloneNode(true));
    const entry = {win, host, parked};
    phone.prepareMove();
    host.replaceWith(parked);
    popouts.set(slot, entry);
    doc.body.append(host);
    phone.show(true);
    labelTab(slot);
    watchFocus(win, slot);
    const onClose = () => {
      if (popouts.get(slot) === entry) returnPhone(slot, false);
    };
    win.addEventListener("pagehide", onClose, {once:true});
    // Also recover if the browser tears down a window without pagehide.
    entry.check = setInterval(() => { if (win.closed) onClose(); }, 750);
    const local = [...phones.keys()].filter(n => !popouts.has(n));
    if (selected === slot && local.length) selected = local[0];
    showLayout(layout === "grid" && local.length !== 1 ? "grid" : selected);
    selectPhone(slot);
  } catch {
    if (popouts.has(slot)) returnPhone(slot);
    else if (win && !win.closed) win.close();
    element("popError").textContent = "Couldn’t open a separate window. Allow pop-ups for this preview and try again.";
    errorTimer = setTimeout(() => { element("popError").textContent = ""; }, 6500);
  } finally {
    openingWindow = false;
  }
}

function returnPhone(slot, closeWindow = true) {
  const entry = popouts.get(slot);
  if (!entry) return;
  const {win, host, parked, check} = entry;
  clearInterval(check);
  popouts.delete(slot);
  const phone = phones.get(slot);
  phone.prepareMove();
  if (editor.ownerDocument === host.ownerDocument) {
    editor.close();
    document.body.append(editor);
  }
  parked.replaceWith(host);
  labelTab(slot);
  if (closeWindow && !win.closed) win.close();
  selected = slot;
  showLayout(phones.size > 1 ? "grid" : slot);
  if (closeWindow) window.focus();
}

window.addEventListener("pagehide", () => {
  const entries = [...popouts.values()];
  popouts.clear();
  for (const {win, check} of entries) {
    clearInterval(check);
    if (!win.closed) win.close();
  }
});

// The first setup page has its own Devices and Add buttons in the footer.
function updateBar() {
  if (!phones.size) return;
  const solo = !popouts.size && phones.size === 1 && !phones.get(selected)?.info().busy;
  if (solo && layout === "grid") return showLayout(selected);
  element("views").hidden = solo;
  for (const phone of phones.values()) phone.toolbar(!solo);
}

function showLayout(next) {
  layout = next;
  if (next !== "grid") selected = next;
  updateBar();
  element("phones").classList.toggle("grid", next === "grid");
  for (const [slot, phone] of phones) {
    element("tab"+slot).setAttribute("aria-pressed", String(slot === next));
    const entry = popouts.get(slot);
    if (entry) entry.parked.hidden = next !== "grid" && slot !== next;
    else phone.show(next === "grid" || slot === next);
  }
  element("grid").setAttribute("aria-pressed", String(next === "grid"));
  element("grid").title = next === "grid" ? "Return to selected tab" : "Show all iPhones";
  element("tab"+selected).parentNode.scrollIntoView({block:"nearest", inline:"nearest"});
  if (!popouts.has(selected)) {
    phones.get(selected).fit();
    phones.get(selected).focus();
  }
}

function mountPane(slot) {
  const host = document.createElement("section");
  host.id = "pane"+slot;
  host.className = "pane";
  element("phones").append(host);
  const group = document.createElement("div");
  group.className = "tab";
  const tab = button("", () => selectPhone(slot), "tabButton");
  tab.id = "tab"+slot;
  tab.setAttribute("aria-controls", host.id);
  tab.setAttribute("aria-pressed", String(layout === slot));
  for (const style of ["tabPhone","tabName"]) {
    const span = document.createElement("span");
    span.className = style;
    tab.append(span);
  }
  const close = button("×", () => closeTab(slot), "closeTab");
  close.id = "close"+slot;
  group.append(tab, close);
  element("tabs").append(group);
  phones.set(slot, createPane(slot));
  labelTab(slot);
  updateBar();
}

function labelTab(slot) {
  const name = phoneName(slot);
  const tab = element("tab"+slot);
  tab.querySelector(".tabName").textContent = tab.title = name;
  const entry = popouts.get(slot);
  tab.classList.toggle("away", !!entry);
  if (entry) {
    tab.title = "Show " + name + " window";
    entry.host.ownerDocument.title = "Phone Harness — " + name;
    entry.host.setAttribute("aria-label", name);
    entry.parked.querySelector("h3").textContent = name;
  }
  const close = element("close"+slot);
  close.title = "Close " + name;
  close.setAttribute("aria-label", close.title);
  element("pane"+slot).setAttribute("aria-label", name);
  phones.get(slot).rename(name);
}

function addPhone() {
  let slot = 1;
  while (phones.has(slot)) slot++;
  mountPane(slot);
  selected = slot;
  showLayout("grid");
  return slot;
}

function closeTab(slot) {
  const phone = phones.get(slot);
  if (!phone) return;
  function removeTab() {
    returnPhone(slot);
    // Keep a reusable setup page and the window's last connection.
    if (phones.size === 1) {
      element("close"+slot).disabled = false;
      showLayout(slot);
      return;
    }
    phone.dispose();
    phones.delete(slot);
    element("pane"+slot).remove();
    element("tab"+slot).parentNode.remove();
    if (selected === slot) selected = phones.keys().next().value;
    showLayout(phones.size > 1 && layout === "grid" ? "grid" : selected);
    renderDirectory();
  }
  if (!phone.info().busy) return removeTab();
  edit("Close " + phoneName(slot) + "?", "This ends mirroring and control for this tab. Other phones stay connected.",
       "Close tab", () => {
         editor.close();
         element("close"+slot).disabled = true;
         phone.stopThen(removeTab);
       });
}

const field = id => editor.querySelector("#"+id);
function edit(title, hint, action, submit, name = null, owner = document) {
  if (editor.open) return editor.ownerDocument.defaultView.focus();
  if (editor.ownerDocument !== owner) owner.body.append(editor);
  field("editTitle").textContent = title;
  field("editHint").textContent = hint;
  const input = field("deviceName");
  input.hidden = name === null;
  input.required = !input.hidden;
  input.value = name || "";
  field("editError").textContent = "";
  field("confirmEdit").textContent = action;
  field("confirmEdit").disabled = false;
  field("editForm").onsubmit = event => {
    event.preventDefault();
    field("confirmEdit").disabled = true;
    submit(input.value.trim());
  };
  editor.showModal();
  if (!input.hidden) input.select();
  else field("cancelEdit").focus();
}

function deviceState(data) {
  if (data.devices) {
    savedPhones = data.devices;
    for (const slot of phones.keys()) labelTab(slot);
    renderDirectory();
  }
  if (data.deviceError) {
    const error = editor.open ? field("editError") : element("directoryError");
    error.textContent = data.deviceError;
    field("confirmEdit").disabled = false;
  } else if (data.deviceAction && data.deviceAction !== "devices") {
    editor.close();
    element("directoryError").textContent = "";
  }
}

function openDevices() {
  window.focus();
  if (directory.open) return;
  element("directoryError").textContent = "";
  element("findDevice").value = "";
  directory.showModal();
  directory.scrollTop = 0;
  renderDirectory();
  phones.get(selected).send({type:"devices"});
}

function connectPhone(id) {
  directory.close();
  const free = n => !popouts.has(n) && phones.get(n).info().available;
  const slot = free(selected) ? selected : [...phones.keys()].find(free) || addPhone();
  showLayout(slot);
  phones.get(slot).start(id);
}

function savePhone(slot, owner = document) {
  const phone = phones.get(slot);
  edit("Save Phone", "Give this iPhone a name on this PC. Confirmed Bluetooth targets are remembered too.",
       "Save", name => phone.send({type:"save", name}), "", owner);
}

function deviceCard(slot, item, info) {
  const name = item?.name || phoneName(slot);
  const card = element("deviceCard").content.firstElementChild.cloneNode(true);
  card.dataset.phone = item?.id || String(slot);
  card.dataset.slot = String(slot);
  card.querySelector("h3").textContent = name;
  const enter = info ? button("Open", () => { directory.close(); selectPhone(slot); })
                     : button("Reconnect", () => connectPhone(item.id));
  enter.setAttribute("aria-label", enter.textContent + " " + name);
  card.querySelector(".deviceName").append(enter);
  const manage = card.querySelector(".manage");
  if (!item && info.live) manage.append(button("Save Phone", () => savePhone(slot)));
  if (item) {
    const change = (type, label) => phones.get(selected).send({type, name:label, id:item.id});
    manage.append(button("Rename", () => edit("Rename phone", "Choose a unique name for this iPhone.",
      "Rename", label => change("rename", label), item.name), "text"));
    if (!info) manage.append(button("Remove", () => edit("Remove " + name + "?",
      "This forgets the saved phone on this PC. Your Windows Bluetooth pairing stays intact.",
      "Remove", () => change("remove")), "text"));
  }

  const rows = card.querySelector("tbody").rows;
  function connection(row, configured, active, status) {
    row.cells[1].textContent = configured ? "Set up" : "—";
    row.cells[1].classList.toggle("past", !!configured);
    row.cells[2].textContent = status;
    row.cells[2].classList.toggle("now", !!active);
  }
  connection(rows[0], item || info?.viewed, info?.live, info?.viewing || "Offline");
  connection(rows[1], item?.control || info?.verified, info?.controlled, info?.input || "Off");
  return card;
}

function renderDirectory() {
  if (!directory.open) return;
  const open = element("openPhones"), saved = element("savedPhones");
  const filter = element("findDevice");
  const term = filter.value.trim().toLowerCase();
  const matches = name => name.toLowerCase().includes(term);
  const current = [...phones].filter(([slot, phone]) => !profileFor(slot) && phone.info().busy);
  filter.hidden = current.length + savedPhones.length < 3 && !filter.value;
  // A saved phone that is also live should have a single, up-to-date card.
  const fresh = current.filter(([slot]) => matches(phoneName(slot)))
    .map(([slot, phone]) => deviceCard(slot, null, phone.info()));
  const known = savedPhones.filter(item => matches(item.name))
    .map(item => deviceCard(item.slot, item, phones.get(item.slot)?.info()));
  // Preserve keyboard focus and scroll when a repeated server update is identical.
  function replace(list, cards) {
    if (cards.length !== list.children.length ||
        cards.some((card, index) => !card.isEqualNode(list.children[index]))) list.replaceChildren(...cards);
  }
  replace(open, fresh);
  replace(saved, known);
  element("emptyDirectory").hidden = !!(fresh.length || known.length);
  element("emptyTitle").textContent = term ? "No matching phones" : "No phones yet";
  element("emptyHint").textContent = term ? "Try another name." :
    "Connect an iPhone, then choose Save Phone below its live screen.";
}

element("findDevice").oninput = renderDirectory;
element("library").onclick = openDevices;
element("doneDevices").onclick = () => directory.close();
field("cancelEdit").onclick = () => editor.close();
element("addDevice").onclick = () => connectPhone();
element("new").onclick = addPhone;
element("grid").onclick = () => showLayout(layout === "grid" ? selected : "grid");
