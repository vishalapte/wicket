// Loaded in <head>, before the page paints: the colour theme, then two listeners.
(function () {
  var KEY = "wicket-theme";
  var dark = window.matchMedia("(prefers-color-scheme: dark)");

  // The owner's choice: light, dark, or auto (the system's), remembered in localStorage.
  function chosen() {
    var stored = window.localStorage.getItem(KEY);
    return stored === "light" || stored === "dark" ? stored : "auto";
  }

  function apply() {
    var choice = chosen();
    var theme = choice === "auto" ? (dark.matches ? "dark" : "light") : choice;
    document.documentElement.setAttribute("data-bs-theme", theme);
    document.querySelectorAll("[data-theme-set]").forEach(function (b) {
      var on = b.getAttribute("data-theme-set") === choice;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  apply();
  dark.addEventListener("change", apply);
  document.addEventListener("DOMContentLoaded", apply);

  // The navbar's light, dark and auto buttons.
  document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("[data-theme-set]");
    if (!button) {
      return;
    }
    var choice = button.getAttribute("data-theme-set");
    if (choice === "auto") {
      window.localStorage.removeItem(KEY);
    } else {
      window.localStorage.setItem(KEY, choice);
    }
    apply();
  });

  // A cron job's switch posts its own form when flipped; the form carries the token.
  document.addEventListener("change", function (event) {
    var box = event.target;
    if (box.matches && box.matches("input[data-submit]")) {
      box.form.submit();
    }
  });
})();
