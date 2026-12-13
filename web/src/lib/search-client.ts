/**
 * The top bar's search box: a combobox with a list of links. The entries load
 * from /search.json the first time the box gets focus. "/" focuses it.
 */
import { search, type SearchEntry } from "./search";

export function initSearch(): void {
  const input = document.querySelector<HTMLInputElement>("#search-input");
  const list = document.querySelector<HTMLUListElement>("#search-results");
  const status = document.querySelector<HTMLElement>("[data-search-status]");
  if (!input || !list || !status) return;

  let entries: SearchEntry[] | null = null;
  let loading: Promise<void> | null = null;
  let results: SearchEntry[] = [];
  let active = -1;

  const load = (): Promise<void> => {
    loading ??= fetch("/search.json")
      .then((r) => (r.ok ? (r.json() as Promise<SearchEntry[]>) : []))
      .then((data) => {
        entries = data;
      })
      .catch(() => {
        entries = [];
      });
    return loading;
  };

  const close = (): void => {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    active = -1;
  };

  const render = (): void => {
    list.replaceChildren(
      ...results.map((r, i) => {
        const li = document.createElement("li");
        li.id = `search-option-${i}`;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", String(i === active));
        const a = document.createElement("a");
        a.href = r.href;
        a.tabIndex = -1;
        const main = document.createElement("span");
        main.textContent = r.label;
        const sub = document.createElement("span");
        sub.textContent = r.sub;
        a.append(main, sub);
        li.append(a);
        return li;
      }),
    );
    if (active >= 0) input.setAttribute("aria-activedescendant", `search-option-${active}`);
    else input.removeAttribute("aria-activedescendant");
  };

  const update = async (): Promise<void> => {
    await load();
    const query = input.value;
    results = search(entries ?? [], query);
    active = -1;
    if (!query.trim()) {
      close();
      status.textContent = "";
      return;
    }
    render();
    list.hidden = results.length === 0;
    input.setAttribute("aria-expanded", String(results.length > 0));
    status.textContent = results.length
      ? `${results.length} results. Use the arrow keys to choose one.`
      : "No results.";
  };

  input.addEventListener("focus", () => void load());
  input.addEventListener("input", () => void update());
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!results.length) return;
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      active = (active + step + results.length) % results.length;
      render();
    } else if (e.key === "Enter") {
      const pick = results[active >= 0 ? active : 0];
      if (pick) {
        e.preventDefault();
        window.location.href = pick.href;
      }
    } else if (e.key === "Escape") {
      close();
    }
  });
  input.addEventListener("blur", () => setTimeout(close, 150));

  document.addEventListener("keydown", (e) => {
    const target = e.target as HTMLElement | null;
    const typing =
      target &&
      (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);
    if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      input.focus();
    }
  });
}
