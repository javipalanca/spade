// Updates the page with the readings of the agent (its JSON endpoint), every 2 seconds.

const CHART = { width: 600, height: 160, min: 17, max: 28 };

function y(value) {
  const { height, min, max } = CHART;
  return height - ((value - min) / (max - min)) * height;
}

function render(state) {
  document.getElementById("temperature").textContent = state.temperature ?? "—";
  document.getElementById("status").textContent = state.too_hot ? "Too hot!" : "OK";
  document.getElementById("reading").classList.toggle("hot", state.too_hot);

  // the line of the last minute, and the threshold
  const step = CHART.width / 59;
  const points = state.readings.map((r, i) => `${(i * step).toFixed(1)},${y(r.value).toFixed(1)}`);
  document.getElementById("line").setAttribute("points", points.join(" "));
  const line = document.getElementById("threshold-line");
  line.setAttribute("y1", y(state.threshold));
  line.setAttribute("y2", y(state.threshold));

  const alerts = document.getElementById("alerts");
  alerts.replaceChildren(
    ...(state.alerts.length ? state.alerts : [{ time: "", text: "None yet." }]).map((alert) => {
      const item = document.createElement("li");
      if (alert.time) {
        const time = document.createElement("time");
        time.textContent = alert.time;
        item.append(time);
      } else {
        item.className = "muted";
      }
      item.append(alert.text); // text, not HTML
      return item;
    }),
  );
}

async function update() {
  try {
    const response = await fetch("/api/readings");
    if (response.ok) render(await response.json());
  } catch {
    // the agent stopped: try again later
  }
}

update();
setInterval(update, 2000);
