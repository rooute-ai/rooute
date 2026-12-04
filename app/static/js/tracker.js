/* Live tracker: polls /r/{id}.json and patches the server-rendered page in place. */
(function () {
  var root = document.getElementById("live");
  if (!root || !window.fetch) return;
  var url = root.getAttribute("data-url");
  var $ = function (id) { return document.getElementById(id); };
  var FAST = 3000, SLOW = 15000, MAX_BACKOFF = 30000, QUIET_POLLS = 5;
  var STAGES = {
    describing: "looking at the photo", checking: "checking it", routing: "finding the department",
    summarising: "writing a summary", embedding: "filing it with similar problems"
  };
  var etag = null, failures = 0, quiet = 0, timer = null, inflight = false;

  function setText(el, text) { if (el && el.textContent !== text) el.textContent = text; }

  // Remember the version the citizen has seen, so My reports can show what changed since.
  function markSeen(version) {
    var id = root.getAttribute("data-id");
    if (!id || !version) return;
    try { localStorage.setItem("rouute-seen:" + id, version); } catch (e) { /* private mode: nothing to remember */ }
  }
  markSeen(root.getAttribute("data-version"));

  function ledeText(d) {
    if (d.status === "with_department") {
      return "The responsible department has this problem" +
        (d.plan_due_at ? " and expects to fix it by " + d.plan_due_at : " and will solve it as soon as possible") + ".";
    }
    if (d.low_priority) return "It is not being worked on right now.";
    if (d.status_label === "Appeal under review") return "Your appeal was received. A person will review this report.";
    if (d.status === "closed") return "This problem has been closed.";
    return "We are finding the department that can solve this. Your report stays on file until it reaches them.";
  }

  function renderJourney(items) {
    var list = $("journey");
    if (!list) {
      list = document.createElement("ol");
      list.className = "journey";
      list.id = "journey";
      var empty = $("journey-empty");
      if (empty) { empty.parentNode.insertBefore(list, empty); empty.hidden = true; }
    }
    var have = list.children.length, prefixSame = have <= items.length;
    for (var i = 0; prefixSame && i < have; i++) {
      var p = list.children[i].querySelector("p");
      if (!p || p.textContent !== items[i].text) prefixSame = false;
    }
    if (!prefixSame) { list.textContent = ""; have = 0; }
    for (var j = have; j < items.length; j++) {
      var li = document.createElement("li");
      var cap = document.createElement("span");
      cap.className = "caption";
      cap.textContent = items[j].at.slice(0, 16).replace("T", " ") + " · " + (items[j].kind === "comment" ? "comment" : "update");
      var p2 = document.createElement("p");
      p2.textContent = items[j].text;
      li.appendChild(cap);
      li.appendChild(p2);
      if (have > 0) li.className = "fresh";
      list.appendChild(li);
    }
  }

  function render(d) {
    markSeen(d.version);
    setText($("status-label"), d.status_label);
    $("status-dot").classList.toggle("off", d.status === "closed");
    var ap = $("appeal");
    if (ap) ap.hidden = !d.appealable;
    setText($("lede").querySelector("p"), ledeText(d));
    var count = $("count");
    count.hidden = d.report_count <= 1;
    setText(count, d.report_count + " people reported this problem");
    setText($("category"), d.category || "Being identified");

    var ai = $("ai-read");
    ai.hidden = !d.ai_read;
    if (d.ai_read) {
      ["object", "problem", "severity", "setting"].forEach(function (k) {
        setText(ai.querySelector('[data-ai="' + k + '"]'), d.ai_read[k] || "");
      });
    }
    var prog = $("ai-progress");
    prog.hidden = !d.pending;
    if (d.pending) setText(prog, "AI is reading your report: " + (STAGES[d.stage] || "working on it") + "…");

    $("standing").hidden = !(d.status_description || d.plan);
    $("standing-desc").hidden = !d.status_description;
    setText($("standing-desc"), d.status_description || "");
    $("standing-plan").hidden = !d.plan;
    setText($("standing-plan-text"), d.plan || "");

    renderJourney(d.journey);
  }

  function indicator(online) {
    var ind = $("live-ind");
    ind.hidden = false;
    ind.classList.toggle("offline", !online);
    setText($("live-text"), online ? "Live" : "Offline, retrying");
  }

  function nextDelay() {
    if (failures) return Math.min(FAST * Math.pow(2, failures), MAX_BACKOFF);
    return quiet >= QUIET_POLLS ? SLOW : FAST;
  }

  function schedule(delay) {
    clearTimeout(timer);
    if (document.hidden) return;
    timer = setTimeout(poll, delay);
  }

  function poll() {
    if (inflight || document.hidden) return;
    inflight = true;
    var headers = { "Accept": "application/json" };
    if (etag) headers["If-None-Match"] = etag;
    fetch(url, { headers: headers, cache: "no-store", credentials: "same-origin" }).then(function (res) {
      if (res.status === 304) { failures = 0; quiet++; return null; }
      if (!res.ok) throw new Error("http " + res.status);
      etag = res.headers.get("ETag");
      return res.json().then(function (d) {
        failures = 0;
        render(d);
        quiet = (!d.pending || d.status === "closed") ? quiet + 1 : 0;
      });
    }).then(function () {
      indicator(true);
    }).catch(function () {
      failures++;
      indicator(false);
    }).then(function () {
      inflight = false;
      schedule(nextDelay());
    });
  }

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) { clearTimeout(timer); return; }
    quiet = 0;
    poll();
  });
  window.addEventListener("online", function () { failures = 0; poll(); });
  poll();
})();
