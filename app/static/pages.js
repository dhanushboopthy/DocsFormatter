// The pages of a document as pictures, and two columns of them that scroll together.

import { el } from "./api.js";

// Fill `box` with the pages of one side, "before" or "after". They load when they come into view.
export function showPages(box, job, side) {
  const count = job.pages[side];
  const at = place(box.parentElement);
  if (!count) {
    box.replaceChildren(el("p", { class: "no-pages" }, "The pages cannot be shown here. ",
      side === "after" ? el("a", { href: job.downloads.docx || "#", download: true }, "Download the Word file") : "",
      side === "after" ? " to look at them." : ""));
    return;
  }
  // The size of a Letter page until the picture is there: the column has its full height from the start.
  box.replaceChildren(...Array.from({ length: count }, (_, i) => el("img", {
    class: "page", src: `/api/jobs/${job.id}/pages/${side}/${i + 1}.jpg?v=${job.result}`, width: 1240, height: 1605,
    loading: "lazy", alt: `Page ${i + 1} ${side === "before" ? "of your original" : "of the finished document"}`,
  })));
  go(box.parentElement, at);  // after a change: stay where the person was looking
}

const place = (column) => column.scrollTop / Math.max(1, column.scrollHeight - column.clientHeight);
const go = (column, at) => { column.scrollTop = at * (column.scrollHeight - column.clientHeight); };

// Both columns move together, by how far down each one is: the finished document usually has fewer pages.
export function scrollTogether(one, other) {
  let leads = null, rest;
  for (const [a, b] of [[one, other], [other, one]]) {
    a.addEventListener("scroll", () => {
      if (leads && leads !== a) return;  // this one is being moved by us
      leads = a;
      clearTimeout(rest);
      rest = setTimeout(() => { leads = null; }, 120);
      go(b, place(a));
    });
  }
}
