import { AuthProvider, useAuth } from "../features/auth/AuthProvider";
import { LoginPage, RegisterPage } from "../features/auth/LoginPage";
import { CatalogPage } from "../features/catalog/CatalogPage";
import { RecommendationsPage } from "../features/recommendations/RecommendationsPage";
import { ProfilePage } from "../features/profile/ProfilePage";
import { ManagementPage } from "../features/management/ManagementPage";
import { LandingRedirect, NotFound, useRoute } from "./router";

const NAV = [
  { path: "/home", label: "خانه" },
  { path: "/catalog", label: "کاتالوگ" },
  { path: "/recommendations", label: "پیشنهادها" },
  { path: "/profile", label: "پروفایل" },
] as const;

function Shell(): React.ReactElement {
  const { route, navigate } = useRoute();
  const { profile, loading, signOut } = useAuth();

  return (
    <div className="mx-auto max-w-3xl px-4">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--color-border)] py-3">
        <button
          type="button"
          onClick={() => navigate("/")}
          className="text-xl font-bold"
        >
          ببین‌چی
        </button>

        <nav aria-label="ناوبری اصلی">
          <ul className="flex flex-wrap gap-1">
            {NAV.map((item) => (
              <li key={item.path}>
                <button
                  type="button"
                  onClick={() => navigate(item.path)}
                  aria-current={
                    route.name === item.path.slice(1) ? "page" : undefined
                  }
                  className="min-h-11 rounded-lg px-3 py-2 text-sm"
                >
                  {item.label}
                </button>
              </li>
            ))}
            {profile !== null && profile.role !== "user" ? (
              <li>
                <button
                  type="button"
                  onClick={() => navigate("/management")}
                  className="min-h-11 rounded-lg px-3 py-2 text-sm"
                >
                  مدیریت
                </button>
              </li>
            ) : null}
          </ul>
        </nav>

        <div className="flex items-center gap-2 text-sm">
          {loading ? null : profile === null ? (
            <button type="button" onClick={() => navigate("/login")} className="min-h-11 rounded-lg border border-[var(--color-border)] px-3">
              ورود
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                void signOut().then(() => navigate("/"));
              }}
              className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
            >
              خروج
            </button>
          )}
        </div>
      </header>

      <main id="main">
        {route.name === "landing" ? <LandingRedirect navigate={navigate} /> : null}
        {route.name === "login" ? <LoginPage /> : null}
        {route.name === "register" ? <RegisterPage /> : null}
        {route.name === "home" || route.name === "catalog" ? <CatalogPage /> : null}
        {route.name === "recommendations" ? <RecommendationsPage /> : null}
        {route.name === "profile" ? <ProfilePage /> : null}
        {route.name === "management" ? <ManagementPage /> : null}
        {route.name === "notFound" ? <NotFound /> : null}
      </main>

      <footer className="border-t border-[var(--color-border)] py-6 text-center text-sm text-[var(--color-ink-muted)]">
        ببین‌چی — پروژه‌ی دانشجویی، نسخه‌ی محلی
      </footer>
    </div>
  );
}

export function App(): React.ReactElement {
  return (
    <AuthProvider>
      {/*
        A skip link is the first focusable element: keyboard users reach the
        main region without tabbing through the whole navigation.
      */}
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:right-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:p-2">
        رفتن به محتوای اصلی
      </a>
      <Shell />
    </AuthProvider>
  );
}
