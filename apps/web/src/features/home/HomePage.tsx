import { useEffect, useState } from "react";

import type { Page, TitleCard as TitleCardModel } from "../../app/types";
import { ErrorState, Spinner } from "../../components/States";
import { api } from "../../lib/api";
import { useAuth } from "../auth/AuthProvider";
import { PreviewModal } from "../catalog/PreviewModal";
import { TitleCard } from "../catalog/TitleCard";

interface HomePageProps {
  navigate: (path: string) => void;
}

interface Shelf {
  id: string;
  title: string;
  subtitle: string;
  morePath: string;
  items: TitleCardModel[];
}

const QUICK_CATEGORIES = [
  { label: "🎬 فیلم‌های سینمایی", path: "/catalog?content_type=film" },
  { label: "✨ انیمیشن و انیمه", path: "/catalog?content_type=animation" },
  { label: "📺 سریال‌ها", path: "/catalog?content_type=series" },
  { label: "⚡ اکشن و هیجانی", path: "/catalog?genre=action" },
  { label: "🎭 درام", path: "/catalog?genre=drama" },
  { label: "😂 کمدی", path: "/catalog?genre=comedy" },
  { label: "🚀 علمی‌تخیلی", path: "/catalog?genre=science_fiction" },
  { label: "🪄 فانتزی", path: "/catalog?genre=fantasy" },
];

export function HomePage({ navigate }: HomePageProps): React.ReactElement {
  const { profile } = useAuth();
  const [shelves, setShelves] = useState<Shelf[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<TitleCardModel | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    void Promise.all([
      api.get<Page<TitleCardModel>>("/api/titles/?content_type=film&sort=year_desc&page_size=8"),
      api.get<Page<TitleCardModel>>("/api/titles/?content_type=animation&page_size=8"),
      api.get<Page<TitleCardModel>>("/api/titles/?content_type=series&page_size=8"),
    ])
      .then(([films, animations, series]) => {
        if (cancelled) return;
        setShelves([
          {
            id: "films",
            title: "تازه‌ترین فیلم‌های سینما",
            subtitle: "فیلم‌های برگزیده با پوستر، ژانر و رده‌بندی سنی",
            morePath: "/catalog?content_type=film",
            items: films.results,
          },
          {
            id: "animations",
            title: "دنیای انیمیشن و انیمه",
            subtitle: "آثار سینمایی و سریالی انیمیشن با معرفی کامل",
            morePath: "/catalog?content_type=animation",
            items: animations.results,
          },
          {
            id: "series",
            title: "سریال‌های منتخب",
            subtitle: "مجموعه‌های تلویزیونی همراه با بازیگران و کارگردانان",
            morePath: "/catalog?content_type=series",
            items: series.results,
          },
        ]);
      })
      .catch(() => {
        if (!cancelled) setError("بارگذاری ویترین آثار ناموفق بود.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const welcomeName = profile?.display_name || "دوستِ فیلم‌بین";

  return (
    <div className="grid gap-8">
      <section className="relative overflow-hidden rounded-3xl border border-[var(--color-border)] bg-gradient-to-l from-[var(--color-accent-soft)] via-[var(--color-surface)] to-[var(--color-surface-subtle)] p-6 shadow-xs sm:p-8">
        <div className="grid gap-4 md:grid-cols-[1.5fr_1fr] md:items-center">
          <div className="grid gap-3">
            <span className="inline-flex w-fit items-center gap-1.5 rounded-full bg-[var(--color-surface)] px-3 py-1 text-xs font-bold text-[var(--color-accent)] shadow-2xs">
              سامانهٔ توصیه‌گر ترکیبی LightFM + LightGCN
            </span>
            <h1 className="text-2xl font-extrabold leading-snug sm:text-3xl">
              {profile ? `سلام ${welcomeName}! امشب چی ببینیم؟` : "ببین‌چی؛ کشف هوشمند فیلم، سریال و انیمیشن"}
            </h1>
            <p className="max-w-2xl text-sm leading-7 text-[var(--color-ink-muted)] sm:text-base">
              از میان هزاران فیلم، سریال و انیمیشن همراه با رده‌بندی سنی شفاف، پوستر، کارگردانان، بازیگران و آثار مشابه جست‌وجو کن و پیشنهادهای اختصاصی خودت را دریافت کن.
            </p>
            <div className="flex flex-wrap gap-3 pt-1">
              {profile?.personalization_opt_in ? (
                <button
                  type="button"
                  onClick={() => navigate("/recommendations")}
                  className="min-h-11 rounded-xl bg-[var(--color-accent)] px-5 py-2.5 text-sm font-bold text-white shadow-xs transition hover:opacity-95"
                >
                  مشاهدهٔ پیشنهادهای شخصی تو
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => navigate(profile ? "/catalog" : "/register")}
                  className="min-h-11 rounded-xl bg-[var(--color-accent)] px-5 py-2.5 text-sm font-bold text-white shadow-xs transition hover:opacity-95"
                >
                  {profile ? "گشت‌وگذار در کاتالوگ" : "ساخت حساب و دریافت پیشنهاد"}
                </button>
              )}
              <button
                type="button"
                onClick={() => navigate("/catalog")}
                className="min-h-11 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-5 py-2.5 text-sm font-bold text-[var(--color-ink)] transition hover:bg-[var(--color-surface-subtle)]"
              >
                جست‌وجوی پیشرفته در کاتالوگ
              </button>
            </div>
          </div>

          <div className="grid gap-2.5 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)]/85 p-4 text-xs leading-6">
            <h2 className="text-sm font-bold text-[var(--color-ink)]">دسترسی سریع بر اساس حال‌وهوا و ژانر</h2>
            <div className="flex flex-wrap gap-1.5">
              {QUICK_CATEGORIES.map((cat) => (
                <button
                  key={cat.path}
                  type="button"
                  onClick={() => navigate(cat.path)}
                  className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-ink)] transition hover:border-[var(--color-accent)] hover:bg-[var(--color-accent-soft)]"
                >
                  {cat.label}
                </button>
              ))}
            </div>
          </div>
        </div>
      </section>

      {loading ? <Spinner label="در حال آماده‌سازی ویترین…" /> : null}
      {error ? <ErrorState message={error} /> : null}

      {shelves.map((shelf) => (
        <section key={shelf.id} className="grid gap-3">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div>
              <h2 className="text-xl font-bold text-[var(--color-ink)]">{shelf.title}</h2>
              <p className="text-xs text-[var(--color-ink-muted)]">{shelf.subtitle}</p>
            </div>
            <button
              type="button"
              onClick={() => navigate(shelf.morePath)}
              className="text-sm font-bold text-[var(--color-accent)] hover:underline"
            >
              دیدن همه ←
            </button>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
            {shelf.items.slice(0, 8).map((item) => (
              <TitleCard key={item.id} title={item} onSelect={setSelected} />
            ))}
          </div>
        </section>
      ))}

      <PreviewModal
        title={selected}
        surface="catalog"
        onClose={() => setSelected(null)}
        onSelectSimilar={(sim) => setSelected(sim)}
      />
    </div>
  );
}
