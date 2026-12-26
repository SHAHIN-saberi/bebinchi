import { useCallback, useEffect, useState } from "react";

import { useAuth } from "../features/auth/AuthProvider";
import { COPY } from "../lib/persian";

/**
 * Routing (§16.11).
 *
 * A hand-rolled `history.pushState` router instead of a router package: the
 * approved dependency list contains no router, and adding one would require a
 * decision. The surface is six routes and one catch-all, which is small
 * enough that a dependency would cost more than it saves.
 *
 * Paths:
 *   `/`               → by session and consent
 *   `/login`, `/register`
 *   `/home`           → neutral catalogue landing (C-324)
 *   `/catalog`
 *   `/recommendations`
 *   `/profile`
 *   `/management`
 *   `*`               → not found
 */
export type Route =
  | { name: "landing" }
  | { name: "login" }
  | { name: "register" }
  | { name: "home" }
  | { name: "catalog" }
  | { name: "recommendations" }
  | { name: "profile" }
  | { name: "management" }
  | { name: "notFound" };

export function parseRoute(pathname: string): Route {
  switch (pathname) {
    case "/":
      return { name: "landing" };
    case "/login":
      return { name: "login" };
    case "/register":
      return { name: "register" };
    case "/home":
      return { name: "home" };
    case "/catalog":
      return { name: "catalog" };
    case "/recommendations":
      return { name: "recommendations" };
    case "/profile":
      return { name: "profile" };
    case "/management":
      return { name: "management" };
    default:
      return { name: "notFound" };
  }
}

export function useRoute(): { route: Route; navigate: (path: string) => void } {
  const [route, setRoute] = useState<Route>(() => parseRoute(window.location.pathname));

  useEffect(() => {
    const onPop = () => setRoute(parseRoute(window.location.pathname));
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const navigate = useCallback((path: string) => {
    const [pathname] = path.split("?");
    window.history.pushState({}, "", path);
    setRoute(parseRoute(pathname ?? path));
    window.scrollTo({ top: 0 });
  }, []);

  return { route, navigate };
}

/**
 * Landing decision (§16.11): an opted-in session goes to the feed, an
 * opted-out session to the catalogue, and an anonymous visitor to login.
 */
export function LandingRedirect({ navigate }: { navigate: (path: string) => void }): React.ReactElement {
  const { profile, loading } = useAuth();

  useEffect(() => {
    if (loading) return;
    if (profile === null) {
      navigate("/login");
      return;
    }
    navigate(profile.personalization_opt_in ? "/recommendations" : "/home");
  }, [loading, profile, navigate]);

  return <p className="py-8">{loading ? "…" : ""}</p>;
}

export function NotFound(): React.ReactElement {
  return (
    <div className="py-16 text-center">
      <h1 className="text-2xl font-bold">{COPY.notFound}</h1>
    </div>
  );
}
