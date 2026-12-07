// Last weekend's forecast against the reopen. Every word and figure comes from demo/forecast-record.json,
// which proof/forecast_record.py copies from the forecaster's score and seal files. This file only places it.
(function () {
  const section = document.getElementById("forecast");
  if (!section) return;
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  fetch("demo/forecast-record.json")
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then((rec) => {
      const latest = rec.latest;
      document.getElementById("forecast-heading").textContent = rec.heading;
      document.getElementById("forecast-intro").textContent = rec.intro;
      const tally = document.getElementById("forecast-tally");
      tally.textContent = latest.lines[0];
      const rows = document.getElementById("forecast-rows");
      for (const row of latest.rows) {
        const tr = document.createElement("tr");
        tr.append(el("td", row.stock));
        if (row.result === "PENDING") {
          tr.append(el("td", "–"), el("td", "–"), el("td", "waiting"), el("td", "Pending"));
        } else {
          tr.append(el("td", row.predicted), el("td", row.band),
            el("td", `${row.actual} (${row.reopen_price})`), el("td", row.result, "forecast-result"));
        }
        rows.append(tr);
      }
      document.getElementById("forecast-table").hidden = false;
      const notes = document.getElementById("forecast-notes");
      for (const line of latest.lines.slice(1)) notes.append(el("p", line, "section-note"));
      // Every weekend in the tally is shown, with its caveats, so the total can be read.
      for (const o of rec.older || []) {
        notes.append(el("p", [o.line].concat(o.notes || []).join(" "), "section-note forecast-older"));
      }
      const record = document.getElementById("forecast-record");
      record.textContent = [rec.record_line, rec.upcoming].filter(Boolean).join(" ");
      document.getElementById("forecast-sealed").textContent =
        `Sealed ${latest.sealed_at}. Scored ${latest.scored_at}.`;
      section.dataset.state = "ready";
    })
    .catch(() => {
      document.getElementById("forecast-tally").textContent = "The forecast record did not load.";
      section.dataset.state = "error";
    });
})();
