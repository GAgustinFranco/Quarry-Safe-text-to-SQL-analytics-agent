"use client";

import { useEffect, useState } from "react";

/** Links to the sections of the page. The one being read is marked. */
export function SectionNav({ sections }: { sections: readonly { id: string; title: string }[] }) {
  const [current, setCurrent] = useState<string>();

  useEffect(() => {
    let frame = 0;
    const update = () => {
      frame = 0;
      const boxes = sections.map(({ id }) => ({ id, top: document.getElementById(id)?.getBoundingClientRect().top ?? 0 }));
      const page = document.documentElement;
      if (page.scrollTop + window.innerHeight >= page.scrollHeight - 2) {
        // The last sections cannot reach the top, so the one the reader asked for wins, else the last.
        const asked = boxes.find((b) => `#${b.id}` === window.location.hash && b.top >= 0);
        setCurrent((asked ?? boxes.at(-1))?.id);
      } else {
        setCurrent((boxes.findLast((b) => b.top <= 120) ?? boxes[0]).id);
      }
    };
    const schedule = () => {
      frame ||= requestAnimationFrame(update);
    };
    schedule();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    window.addEventListener("hashchange", schedule);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      window.removeEventListener("hashchange", schedule);
    };
  }, [sections]);

  return (
    <nav className="section-nav" aria-label="On this page">
      <ul>
        {sections.map(({ id, title }) => (
          <li key={id}>
            <a href={`#${id}`} aria-current={current === id ? "location" : undefined}>
              {title}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
