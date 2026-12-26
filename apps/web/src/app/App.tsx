import { AuthProvider, useAuth } from "../features/auth/AuthProvider";
import { LoginPage, RegisterPage } from "../features/auth/LoginPage";
import { CatalogPage } from "../features/catalog/CatalogPage";
import { HomePage } from "../features/home/HomePage";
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
    <div className="app-shell">
      <header className="site-header">
        <button type="button" onClick={() => navigate("/")} className="brand" aria-label="ببین‌چی، صفحهٔ اصلی">
          <span className="brand-mark" aria-hidden="true">ب</span>
          <span className="brand-copy">
            <strong>ببین‌چی</strong>
            <small>قصهٔ بعدی‌ات اینجاست</small>
          </span>
        </button>

        <nav aria-label="ناوبری اصلی" className="main-nav">
          <ul>
            {NAV.map((item) => (
              <li key={item.path}>
                <button
                  type="button"
                  onClick={() => navigate(item.path)}
                  aria-current={route.name === item.path.slice(1) ? "page" : undefined}
                  className="nav-link"
                >
                  {item.label}
                </button>
              </li>
            ))}
            {profile !== null && profile.role !== "user" ? (
              <li>
                <button type="button" onClick={() => navigate("/management")} className="nav-link">
                  مدیریت
                </button>
              </li>
            ) : null}
          </ul>
        </nav>

        <div className="account-actions">
          {loading ? null : profile === null ? (
            <button type="button" onClick={() => navigate("/login")} className="button button--quiet">
              ورود / ثبت‌نام
            </button>
          ) : (
            <button
              type="button"
              onClick={() => { void signOut().then(() => navigate("/")); }}
              className="button button--quiet"
            >
              خروج
            </button>
          )}
        </div>
      </header>

      <main id="main" className="page-content">
        {route.name === "landing" ? <LandingRedirect navigate={navigate} /> : null}
        {route.name === "login" ? <LoginPage /> : null}
        {route.name === "register" ? <RegisterPage /> : null}
        {route.name === "home" ? <HomePage navigate={navigate} /> : null}
        {route.name === "catalog" ? <CatalogPage /> : null}
        {route.name === "recommendations" ? <RecommendationsPage /> : null}
        {route.name === "profile" ? <ProfilePage /> : null}
        {route.name === "management" ? <ManagementPage /> : null}
        {route.name === "notFound" ? <NotFound /> : null}
      </main>

      <footer className="site-footer">
        <span>ببین‌چی</span>
        <span>برای پیدا کردن قصه‌ای که به حال‌وهوایت می‌خورد</span>
        <span>نسخهٔ محلی</span>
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
