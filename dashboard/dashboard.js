"use strict";

const sourceLabel = document.querySelector("#source");
const range = document.querySelector("#range");
const stamp = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});
const clock = new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit"});
const datedClock = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
});
const readingStamp = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "medium"});
const readingNumber = new Intl.NumberFormat(undefined, {minimumFractionDigits: 1, maximumFractionDigits: 20});
const readingsBody = document.querySelector("#readings");
const readingPages = document.querySelector(".reading-pages");
const readingCount = document.querySelector("#reading-count");
const newerReadings = document.querySelector("#newer-readings");
const olderReadings = document.querySelector("#older-readings");
const readingsPerPage = 25;
const when = value => stamp.format(new Date(value * 1000));
const formatCondition = value => value.replaceAll("_", " ");
let latest;
let requestNumber = 0;
let readingPage = 0;
let source = "dht11";

function plot(id, data, field, hours) {
  const canvas = document.querySelector(id);
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const pixelRatio = window.devicePixelRatio || 1;
  canvas.width = width * pixelRatio;
  canvas.height = height * pixelRatio;
  const ctx = canvas.getContext("2d");
  ctx.scale(pixelRatio, pixelRatio);
  const values = data.readings.filter(row => row.status === "ok").map(row => row[field]);
  const end = data.as_of;
  const start = end - hours * 3600;
  const labels = canvas.nextElementSibling;
  const formatter = new Date(start * 1000).toDateString() === new Date(end * 1000).toDateString()
    ? clock : datedClock;
  labels.replaceChildren(...[start, end].map(time => {
    const span = document.createElement("span");
    span.textContent = formatter.format(new Date(time * 1000));
    return span;
  }));
  ctx.font = "11px system-ui";
  ctx.fillStyle = "#a7b9af";
  if (!values.length) {
    ctx.fillText("No readings in this range", 0, height / 2);
    return;
  }
  const low = Math.floor(Math.min(...values) / 5) * 5;
  const high = Math.max(low + 5, Math.ceil(Math.max(...values) / 5) * 5);
  const left = 35, right = width - 5, top = 10, bottom = height - 10;
  ctx.strokeStyle = "#34453c";
  ctx.beginPath();
  for (const value of [high, (high + low) / 2, low]) {
    const y = bottom - (value - low) / (high - low) * (bottom - top);
    ctx.fillText(Number.isInteger(value) ? value : value.toFixed(1), 0, y + 4);
    ctx.moveTo(left, y);
    ctx.lineTo(right, y);
  }
  ctx.stroke();
  const color = getComputedStyle(canvas).getPropertyValue("--accent").trim();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = 2;
  const points = [];
  let prior;
  ctx.beginPath();
  for (const row of data.readings) {
    if (row.status !== "ok") {
      prior = undefined;
      continue;
    }
    const x = left + Math.max(0, Math.min(1, (row.observed_at - start) / (end - start))) * (right - left);
    const y = bottom - (row[field] - low) / (high - low) * (bottom - top);
    if (prior !== undefined && row.observed_at - prior <= 180) ctx.lineTo(x, y);
    else ctx.moveTo(x, y);
    points.push([x, y]);
    prior = row.observed_at;
  }
  ctx.stroke();
  ctx.beginPath();
  for (const [x, y] of points) {
    ctx.moveTo(x + 1.6, y);
    ctx.arc(x, y, 1.6, 0, Math.PI * 2);
  }
  ctx.fill();
}

function charts(data, hours) {
  plot("#temp-chart", data, "temperature_c", hours);
  plot("#humidity-chart", data, "humidity_pct", hours);
}

function showReadings(readings) {
  const total = readings.length;
  const lastPage = Math.max(0, Math.ceil(total / readingsPerPage) - 1);
  readingPage = Math.min(readingPage, lastPage);
  const first = readingPage * readingsPerPage;
  const end = Math.min(first + readingsPerPage, total);

  readingsBody.replaceChildren();
  if (!total) {
    const empty = readingsBody.insertRow().insertCell();
    empty.colSpan = 3;
    empty.textContent = "No readings in this range";
  }
  for (let index = first; index < end; index++) {
    const sample = readings[total - index - 1];
    const row = readingsBody.insertRow();
    const date = new Date(sample.observed_at * 1000);
    const time = document.createElement("time");
    time.dateTime = date.toISOString();
    time.textContent = readingStamp.format(date);
    row.insertCell().append(time);
    if (sample.status === "read_error") {
      const cell = row.insertCell();
      cell.colSpan = 2;
      cell.textContent = "Sensor read error";
    } else {
      row.insertCell().textContent = readingNumber.format(sample.temperature_c);
      row.insertCell().textContent = readingNumber.format(sample.humidity_pct);
    }
  }
  readingPages.hidden = lastPage === 0;
  readingCount.textContent = total ? `${first + 1}–${end} of ${total} readings` : "";
  newerReadings.disabled = readingPage === 0;
  olderReadings.disabled = readingPage === lastPage;
}

function show(data, hours) {
  const reading = data.readings.findLast(row => row.status === "ok");
  const label = data.demo ? "Local demo replay" : "AWS DynamoDB • refreshes every 60 seconds";
  document.querySelector("#status").textContent = reading
    ? label + " · latest valid reading " + when(reading.observed_at)
    : label + " · no valid reading in this range";
  document.querySelector("#temp").textContent = reading ? reading.temperature_c.toFixed(1) : "—";
  document.querySelector("#humidity").textContent = reading ? reading.humidity_pct.toFixed(1) : "—";
  document.querySelector("#active").textContent = data.conditions.length
    ? "Active: " + data.conditions.map(formatCondition).join(", ")
    : data.last_seen ? "No active alerts" : "Waiting for the first sample";
  const body = document.querySelector("#alerts");
  body.replaceChildren();
  if (!data.alerts.length) {
    const cell = body.insertRow().insertCell();
    cell.colSpan = 3;
    cell.textContent = "No alerts in this range";
  }
  for (const alert of data.alerts) {
    const row = body.insertRow();
    row.insertCell().textContent = when(alert.observed_at);
    row.insertCell().textContent = formatCondition(alert.condition);
    const state = row.insertCell();
    state.textContent = alert.status;
    state.className = alert.status;
  }
  charts(data, hours);
  showReadings(data.readings);
}

async function refresh() {
  const request = ++requestNumber;
  const hours = Number(range.value);
  try {
    const query = new URLSearchParams({source, hours});
    const response = await fetch("/api/telemetry?" + query);
    if (!response.ok) throw new Error("Telemetry query failed");
    const data = await response.json();
    if (request === requestNumber) {
      if (data.demo && source === "dht11") {
        source = "simulated";
        sourceLabel.textContent = "Simulator";
        return refresh();
      }
      if (!latest || latest.hours !== hours) {
        readingPage = 0;
      }
      latest = {data, hours};
      show(data, hours);
    }
  } catch {
    if (request === requestNumber) {
      const previous = latest && latest.hours === hours;
      if (!previous) {
        latest = undefined;
        readingPage = 0;
        show({demo: false, as_of: Date.now() / 1000, readings: [], alerts: [], conditions: []}, hours);
      }
      document.querySelector("#status").textContent = previous
        ? "Refresh failed. Showing the last loaded snapshot."
        : "Could not load telemetry.";
    }
  }
}

range.addEventListener("change", refresh);
newerReadings.addEventListener("click", () => {
  readingPage--;
  showReadings(latest.data.readings);
});
olderReadings.addEventListener("click", () => {
  readingPage++;
  showReadings(latest.data.readings);
});
window.addEventListener("resize", () => latest && charts(latest.data, latest.hours));
setInterval(refresh, 60000);
refresh();
