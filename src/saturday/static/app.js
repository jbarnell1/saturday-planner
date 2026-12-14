// Saturday Planner. Everything works without this file; it adds the chat thread and a
// "working" state on buttons that take a while.
(function () {
  "use strict";

  document.querySelectorAll("form[data-busy]").forEach(function (form) {
    form.addEventListener("submit", function () {
      var button = form.querySelector("button");
      if (button) {
        button.textContent = form.dataset.busy;
        button.classList.add("busy");
      }
    });
  });

  var repeat = document.querySelector("[data-repeat]");
  if (repeat) {
    var updateRepeat = function () {
      repeat.form.querySelectorAll("[data-repeat-option]").forEach(function (option) {
        option.hidden = option.dataset.repeatOption !== repeat.value;
        var field = option.querySelector("input");
        if (field) {
          field.disabled = option.hidden;
          field.required = !option.hidden;
        }
      });
    };
    repeat.addEventListener("change", updateRepeat);
    updateRepeat();
  }

  var chat = document.querySelector("form[data-chat]");
  var thread = document.querySelector("[data-thread]");
  if (thread) thread.scrollTop = thread.scrollHeight;
  if (chat && thread && window.fetch) {
    chat.addEventListener("submit", function (event) {
      event.preventDefault();
      var input = chat.querySelector("input[name=text]");
      var text = input.value.trim();
      if (!text) return;
      var empty = thread.querySelector(".empty");
      if (empty) empty.remove();
      add("user", text);
      var pending = add("assistant pending", "Thinking it over…");
      var button = chat.querySelector("button");
      var body = new URLSearchParams(new FormData(chat));
      input.value = "";
      input.disabled = button.disabled = true;
      fetch(chat.action, {
        method: "POST",
        headers: { Accept: "application/json" },
        body: body,
        credentials: "same-origin",
      })
        .then(function (response) { return response.json(); })
        .then(function (out) {
          pending.className = "msg assistant";
          pending.textContent = out.reply || out.error || "Something went wrong.";
          if (out.changed) {
            pending.textContent += " (Updating the options…)";
            setTimeout(function () { location.reload(); }, 900);
          }
        })
        .catch(function () {
          pending.className = "msg assistant";
          pending.textContent = "That did not go through. Try again.";
        })
        .finally(function () {
          input.disabled = button.disabled = false;
          input.focus();
        });
    });
  }

  function add(kind, text) {
    var p = document.createElement("p");
    p.className = "msg " + kind;
    p.textContent = text;
    thread.appendChild(p);
    thread.scrollTop = thread.scrollHeight;
    return p;
  }

  if (location.hash === "#prompts") {
    var prompts = document.getElementById("prompts");
    if (prompts) prompts.open = true;
  }

  var more = document.querySelector(".more-nav");
  if (more) {
    document.addEventListener("click", function (event) {
      if (!more.contains(event.target)) more.open = false;
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && more.open) {
        more.open = false;
        more.querySelector("summary").focus();
      }
    });
  }

  if ("serviceWorker" in navigator) {
    var base = document.body.dataset.base || "";
    navigator.serviceWorker.register(base + "/sw.js", { scope: base + "/" }).catch(function () {});
  }
})();
