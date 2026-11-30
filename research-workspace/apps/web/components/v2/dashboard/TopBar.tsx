"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Fragment, useMemo, useRef, useState } from "react";
import { ChevronRight, Menu01 } from "@untitledui/icons";
import { Notification01Icon, Search01Icon } from "@hugeicons/core-free-icons";
import Icon, { huge, untitled } from "./Icon";
import { useShell } from "./DashboardShell";
import { useProjects } from "../V2Frame";
import type { Project } from "@/lib/types";
import { projectHref } from "@/lib/v2/routes";

/**
 * Figma "Top Bar": height 64, padding 16/40, white, bottom border #EDEDF0.
 * Breadcrumb Inter 16/24 (-2%): "Main Menu" #667085 › current #285CE0 (500).
 * Search 272 x 40, radius 10, padding 10/12, gap 8.
 * Bell button 40 x 40, radius 10, border #EDEDF0; bell #101D37 + 8px #285CE0 dot.
 */
export default function TopBar({
  current,
  trail = [],
}: {
  current: string;
  /** intermediate crumbs between "Main Menu" and the current page */
  trail?: { label: string; href: string }[];
}) {
  const { openMenu } = useShell();
  const { projects, loading: projectsLoading } = useProjects();
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  /** Case-insensitive substring match on project name or code (e.g. "P-046", "Solid-State"). */
  const q = query.trim().toLowerCase();
  const matches = useMemo(
    () =>
      q
        ? projects
            .filter((p) => `${p.name} ${p.code ?? ""}`.toLowerCase().includes(q))
            .slice(0, 8)
        : [],
    [projects, q],
  );

  const goTo = (p: Project) => {
    setOpen(false);
    setQuery("");
    router.push(projectHref(p));
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" && matches.length) {
      e.preventDefault();
      setOpen(true);
      setActive((a) => Math.min(a + 1, matches.length - 1));
    } else if (e.key === "ArrowUp" && matches.length) {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter") {
      if (matches.length) {
        e.preventDefault();
        goTo(matches[active] ?? matches[0]);
      }
    } else if (e.key === "Escape") {
      setOpen(false);
      inputRef.current?.blur();
    }
  };

  return (
    <header className="sticky top-0 z-30 flex h-16 shrink-0 items-center justify-between gap-4 border-b border-[#EDEDF0] bg-white px-4 sm:px-6 lg:px-10">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={openMenu}
          aria-label="Open menu"
          className="flex size-10 shrink-0 items-center justify-center rounded-[10px] border border-[#EDEDF0] text-[#101D37] lg:hidden"
        >
          <Icon icon={untitled(Menu01)} size={20} />
        </button>
        <nav
          aria-label="Breadcrumb"
          className="flex min-w-0 items-center gap-1 text-base leading-[1.5] tracking-[-0.02em]"
        >
          <span className="hidden text-body sm:inline">Main Menu</span>
          <Icon
            icon={untitled(ChevronRight)}
            size={16}
            className="hidden shrink-0 text-body sm:block"
          />
          {trail.map((c) => (
            <Fragment key={c.href}>
              <Link href={c.href} className="hidden text-body hover:text-[#101D37] sm:inline">
                {c.label}
              </Link>
              <Icon
                icon={untitled(ChevronRight)}
                size={16}
                className="hidden shrink-0 text-body sm:block"
              />
            </Fragment>
          ))}
          <span className="truncate font-medium text-blue">{current}</span>
        </nav>
      </div>

      <div className="flex shrink-0 items-center gap-3">
        <div className="relative hidden md:block">
          <label className="flex h-10 w-[272px] items-center gap-2 rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-2.5">
            <Icon icon={huge(Search01Icon)} size={16} className="shrink-0 text-body" />
            <input
              ref={inputRef}
              type="search"
              placeholder="Search workspace"
              aria-label="Search projects"
              role="combobox"
              aria-expanded={open && q !== ""}
              aria-controls="topbar-search-results"
              aria-activedescendant={open && matches[active] ? `topbar-search-${matches[active].id}` : undefined}
              autoComplete="off"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setActive(0);
                setOpen(true);
              }}
              onFocus={() => {
                if (query.trim()) setOpen(true);
              }}
              onBlur={() => setOpen(false)}
              onKeyDown={onKeyDown}
              className="w-full min-w-0 bg-transparent text-sm leading-[1.5] tracking-[-0.02em] text-[#101D37] outline-none placeholder:text-body"
            />
          </label>
          {open && q !== "" && (
            <div
              id="topbar-search-results"
              role="listbox"
              aria-label="Project search results"
              /* keep focus in the input so a click on a result lands before blur closes this */
              onMouseDown={(e) => e.preventDefault()}
              className="absolute right-0 top-[calc(100%+6px)] z-50 w-[272px] overflow-hidden rounded-[10px] border border-[#EDEDF0] bg-white shadow-lg"
            >
              {projectsLoading ? (
                <p className="px-3 py-2.5 text-sm text-body">Loading projects…</p>
              ) : matches.length === 0 ? (
                <p className="px-3 py-2.5 text-sm text-body">No projects match “{query.trim()}”.</p>
              ) : (
                <ul>
                  {matches.map((p, i) => (
                    <li key={p.id} id={`topbar-search-${p.id}`} role="option" aria-selected={i === active}>
                      <Link
                        href={projectHref(p)}
                        onClick={() => {
                          setOpen(false);
                          setQuery("");
                        }}
                        onMouseEnter={() => setActive(i)}
                        className={`flex flex-col px-3 py-2 text-sm leading-[1.4] ${i === active ? "bg-[#EEF4FF]" : ""}`}
                      >
                        <span className="truncate font-medium text-[#101D37]">{p.name}</span>
                        {p.code ? <span className="text-xs text-body">{p.code}</span> : null}
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
        <button
          type="button"
          aria-label="Notifications"
          className="relative flex size-10 items-center justify-center rounded-[10px] border border-[#EDEDF0] bg-white p-2.5 text-[#101D37]"
        >
          <Icon icon={huge(Notification01Icon)} size={20} />
          <span className="absolute top-[9px] left-[22.2px] size-2 rounded-full bg-blue" />
        </button>
      </div>
    </header>
  );
}
