// Light or dark: the system's choice until the visitor picks one with the #theme button.
// The choice is kept in localStorage, so every page of the site shares it. A classic
// script in <head>: it sets the theme before the first paint. The CSS reads it as
// color-scheme on <html>, and each color token is light-dark(light, dark).
// Same file in site/ and in both demo pages; site/tests checks the copies match.
(() => {
  const root = document.documentElement;
  const system = matchMedia("(prefers-color-scheme: dark)");
  const LABEL = {
    pt: { dark: "Tema escuro", light: "Tema claro" },
    en: { dark: "Dark theme", light: "Light theme" },
  };
  let saved = null;
  try {
    saved = localStorage.getItem("theme");
  } catch {
    // storage blocked: follow the system
  }
  if (saved === "light" || saved === "dark") root.dataset.theme = saved;

  const current = () => root.dataset.theme || (system.matches ? "dark" : "light");
  const other = () => (current() === "dark" ? "light" : "dark");

  function label(button) {
    const lang = root.lang.startsWith("en") ? "en" : "pt";
    button.textContent = LABEL[lang][other()];
  }

  document.addEventListener("DOMContentLoaded", () => {
    const button = document.getElementById("theme");
    if (!button) return;
    label(button);
    button.addEventListener("click", () => {
      root.dataset.theme = other();
      try {
        localStorage.setItem("theme", root.dataset.theme);
      } catch {
        // storage blocked: the choice lasts for this page only
      }
      label(button);
    });
    // the page sets <html lang> when the visitor switches languages
    new MutationObserver(() => label(button)).observe(root, { attributeFilter: ["lang"] });
    system.addEventListener("change", () => label(button));
  });
})();
