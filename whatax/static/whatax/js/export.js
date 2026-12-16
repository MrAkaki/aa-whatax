/* CSV export icon for every Whale Tax table (top-right corner). */
(function () {
  "use strict";

  // Same "No records." placeholder rule as pagination.js / search.js.
  function isPlaceholderRow(row) {
    var first = row.cells[0];
    return row.cells.length === 1 && first && first.colSpan > 1;
  }

  // Visible text of a cell, without the controls in it (buttons, forms).
  // A cell can give an exact value with data-export="...".
  function cellText(cell) {
    if (cell.hasAttribute("data-export")) return cell.getAttribute("data-export");
    var clone = cell.cloneNode(true);
    var selects = cell.querySelectorAll("select");
    clone.querySelectorAll("select").forEach(function (sel, i) {
      var orig = selects[i];
      var opt = orig && orig.options[orig.selectedIndex];
      sel.replaceWith(document.createTextNode(opt ? opt.text : ""));
    });
    clone.querySelectorAll("button, input, textarea, script, .btn").forEach(function (el) {
      el.remove();
    });
    return clone.textContent.replace(/\s+/g, " ").trim();
  }

  function csvField(value) {
    // Keep spreadsheets from running a cell as a formula (negative numbers stay numbers).
    if (/^[=+@]/.test(value) || /^-[^\d.]/.test(value)) value = "'" + value;
    return /[",\r\n]/.test(value) ? '"' + value.replace(/"/g, '""') + '"' : value;
  }

  // Header + every row that matches the current search (all pages, not just this one).
  function tableRows(table) {
    var rows = [];
    if (table.tHead) {
      Array.prototype.forEach.call(table.tHead.rows, function (row) {
        rows.push(Array.prototype.map.call(row.cells, cellText));
      });
    }
    var body = [];
    Array.prototype.forEach.call(table.tBodies, function (tbody) {
      body = body.concat(Array.prototype.slice.call(tbody.rows));
    });
    if (table.tFoot) body = body.concat(Array.prototype.slice.call(table.tFoot.rows));
    body.forEach(function (row) {
      if (isPlaceholderRow(row) || row.dataset.whataxFiltered === "out") return;
      rows.push(Array.prototype.map.call(row.cells, cellText));
    });

    // Drop columns that are empty everywhere (pure action columns).
    var width = rows.reduce(function (w, r) { return Math.max(w, r.length); }, 0);
    var keep = [];
    for (var c = 0; c < width; c++) {
      if (rows.some(function (r) { return r[c]; })) keep.push(c);
    }
    return rows.map(function (r) {
      return keep.map(function (c) { return r[c] || ""; });
    });
  }

  function slug(text) {
    return (text || "table")
      .toLowerCase()
      .normalize("NFKD")
      .replace(/[^\w]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 60) || "table";
  }

  function download(table, name) {
    var csv = tableRows(table)
      .map(function (r) { return r.map(csvField).join(","); })
      .join("\r\n");
    // BOM so Excel reads UTF-8 (m³, accents) correctly.
    var blob = new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = slug(name) + "_" + new Date().toISOString().slice(0, 10) + ".csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 0);
  }

  function makeButton(table, name) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm btn-link p-0 lh-1 text-reset opacity-75 whatax-export";
    btn.title = "Export CSV";
    btn.setAttribute("aria-label", "Export table as CSV");
    btn.innerHTML = '<i class="fas fa-file-csv"></i>';
    btn.addEventListener("click", function () { download(table, name); });
    return btn;
  }

  // Card header's top-right corner when the card holds just this table.
  function placeInHeader(header, btn) {
    if (!header.classList.contains("d-flex")) {
      btn.classList.add("float-end", "ms-2");
      header.insertBefore(btn, header.firstChild);
      return;
    }
    var kids = header.children;
    if (kids.length < 2) {
      btn.classList.add("ms-auto");
      header.appendChild(btn);
      return;
    }
    // Keep the header's right-hand group together with the icon.
    var last = kids[kids.length - 1];
    var group = document.createElement("span");
    group.className = "d-flex align-items-center gap-2";
    header.replaceChild(group, last);
    group.appendChild(last);
    group.appendChild(btn);
  }

  // Otherwise a small bar just above the table (sharing the search row if there is one).
  function placeAboveTable(table, btn) {
    var search = table.previousElementSibling;
    var bar = document.createElement("div");
    bar.className = "d-flex justify-content-end align-items-start gap-2 mb-1";
    if (search && search.classList.contains("whatax-search")) {
      bar.classList.replace("justify-content-end", "justify-content-between");
      table.parentNode.insertBefore(bar, search);
      bar.appendChild(search);
    } else {
      table.parentNode.insertBefore(bar, table);
    }
    bar.appendChild(btn);
  }

  function setup(table) {
    if (table.hasAttribute("data-no-export") || !table.tBodies.length) return;
    var card = table.closest(".card");
    var header = card && card.querySelector(":scope > .card-header");
    var alone = card && card.querySelectorAll("table").length === 1;
    var name =
      table.getAttribute("data-export-name") ||
      (header && header.textContent.replace(/\s+/g, " ").trim()) ||
      document.title;
    var btn = makeButton(table, name);
    if (header && alone) placeInHeader(header, btn);
    else placeAboveTable(table, btn);
  }

  function init() {
    document.querySelectorAll(".whatax-content table").forEach(setup);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
