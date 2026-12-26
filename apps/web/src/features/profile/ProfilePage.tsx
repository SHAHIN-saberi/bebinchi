import { useEffect, useRef, useState } from "react";

import { useAuth } from "../auth/AuthProvider";
import { api, ApiFailure, uploadPhoto } from "../../lib/api";
import { COPY, toPersianDigits } from "../../lib/persian";
import type { Profile } from "../../app/types";

const MAX_CODE_POINTS = 80;

/**
 * Profile screen (§16.9, §16.11).
 *
 * Details that are easy to flatten by accident:
 *
 * - an empty string and "not set" are **different values** (C-314/C-302), so
 *   the field writes `null` only when the user clears it deliberately;
 * - the delete flow is a confirmation dialog with no password re-entry
 *   (C-192), and it says plainly what is kept and what is erased (C-460);
 * - the photo input validates type and size before uploading, so a user gets
 *   an instant reason instead of a round trip.
 */
export function ProfilePage(): React.ReactElement {
  const { profile, setProfile, signOut } = useAuth();
  const [displayName, setDisplayName] = useState(profile?.display_name ?? "");
  const [age, setAge] = useState(profile?.age_years === null || profile?.age_years === undefined ? "" : String(profile.age_years));
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setDisplayName(profile?.display_name ?? "");
    setAge(profile?.age_years === null || profile?.age_years === undefined ? "" : String(profile.age_years));
  }, [profile]);

  if (profile === null) {
    return <p className="py-8">{COPY.forbidden}</p>;
  }

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setMessage(null);

    if (Array.from(displayName).length > MAX_CODE_POINTS) {
      setError(`نام نمایشی حداکثر ${MAX_CODE_POINTS} نویسه است.`);
      return;
    }

    const normalizedAge = age
      .trim()
      .replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)))
      .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
    const parsedAge = normalizedAge === "" ? null : Number(normalizedAge);
    if (parsedAge !== null && (!Number.isInteger(parsedAge) || parsedAge < 13 || parsedAge > 120)) {
      setError("سن باید عددی صحیح بین ۱۳ تا ۱۲۰ سال باشد.");
      return;
    }

    const payload: Record<string, unknown> = {
      // An empty box means "unset", which the API spells `null`.
      display_name: displayName === "" ? null : displayName,
      age_years: parsedAge,
    };

    try {
      const updated = await api.patch<Profile>("/api/auth/me/", payload);
      setProfile(updated);
      setMessage("ذخیره شد.");
    } catch (failure) {
      if (failure instanceof ApiFailure) {
        setError(failure.fieldMessage("display_name") ?? failure.fieldMessage("age_years") ?? failure.detail ?? "ذخیره نشد.");
      }
    }
  }

  async function onPhoto(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (file === undefined) return;
    setError(null);
    setMessage(null);
    if (!["image/jpeg", "image/png"].includes(file.type)) {
      setError("فقط عکس JPEG یا PNG مجاز است.");
      return;
    }
    if (file.size > 2 * 1024 * 1024) {
      setError("حجم عکس حداکثر ۲ مگابایت است.");
      return;
    }
    try {
      await uploadPhoto(file);
      setMessage("عکس به‌روزرسانی شد.");
    } catch (failure) {
      if (failure instanceof ApiFailure) setError(failure.fieldMessage("image") ?? failure.message);
    } finally {
      if (fileInput.current !== null) fileInput.current.value = "";
    }
  }

  async function removePhoto() {
    await api.delete<void>("/api/auth/me/photo/");
    setMessage("عکس حذف شد.");
  }

  async function deleteAccount() {
    await api.delete<void>("/api/auth/me/");
    await signOut().catch(() => undefined);
    window.location.assign("/");
  }

  return (
    <div className="mx-auto grid max-w-xl gap-6 py-6">
      <h1 className="text-2xl font-bold">پروفایل</h1>

      <section className="grid gap-3 rounded-xl border border-[var(--color-border)] p-4">
        <h2 className="font-bold">عکس پروفایل</h2>
        <p className="text-sm text-[var(--color-ink-muted)]">
          فقط خودت می‌توانی عکست را ببینی. JPEG یا PNG، حداکثر ۲ مگابایت.
        </p>
        <div className="flex flex-wrap gap-2">
          <label className="inline-flex min-h-11 cursor-pointer items-center rounded-lg border border-[var(--color-border)] px-4">
            <span>انتخاب عکس</span>
            <input
              ref={fileInput}
              type="file"
              accept="image/jpeg,image/png"
              onChange={onPhoto}
              className="sr-only"
            />
          </label>
          <button type="button" onClick={() => void removePhoto()} className="min-h-11 rounded-lg border border-[var(--color-border)] px-4">
            حذف عکس
          </button>
        </div>
      </section>

      <form onSubmit={save} className="grid gap-4 rounded-xl border border-[var(--color-border)] p-4">
        <h2 className="font-bold">اطلاعات حساب</h2>

        <label className="grid gap-1">
          <span>ایمیل</span>
          <input value={profile.email} readOnly dir="ltr" className="min-h-11 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-alt)] px-3" />
        </label>

        <label className="grid gap-1">
          <span>نام نمایشی</span>
          <input
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
            className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
          />
          <span className="text-sm text-[var(--color-ink-muted)]">
            {MAX_CODE_POINTS - Array.from(displayName).length} نویسه باقی مانده
          </span>
        </label>

        <label className="grid gap-1">
          <span>سن (اختیاری)</span>
          <input
            type="number"
            min={13}
            max={120}
            inputMode="numeric"
            value={age}
            onChange={(event) => setAge(event.target.value)}
            className="min-h-11 rounded-lg border border-[var(--color-border)] px-3"
          />
          <span className="text-sm text-[var(--color-ink-muted)]">
            برای اینکه اثر نامناسب سنت پیشنهاد نشود. فقط سال کامل.
          </span>
        </label>

        <p className="text-sm text-[var(--color-ink-muted)]">
          رضایت شخصی‌سازی: {profile.personalization_opt_in ? "داده شده" : "داده نشده"}
        </p>

        {message === null ? null : <p role="status" className="text-sm">{message}</p>}
        {error === null ? null : <p role="alert" className="text-[var(--color-danger)]">{error}</p>}

        <button type="submit" className="justify-self-start min-h-11 rounded-lg bg-[var(--color-ink)] px-6 py-2 text-white">
          ذخیره
        </button>
      </form>

      <section className="grid gap-3 rounded-xl border border-[var(--color-danger)] p-4">
        <h2 className="font-bold">حذف حساب</h2>
        <p className="text-sm">
          با حذف حساب، ایمیل، رمز، نام نمایشی، سن، عکس و نشست‌ها پاک می‌شوند. نظرهای تأییدشده و
          امتیازها بدون هیچ نشانی از هویت باقی می‌مانند تا فهرست‌ها به‌هم نریزند.
        </p>
        <button
          type="button"
          onClick={() => setConfirmingDelete(true)}
          className="justify-self-start min-h-11 rounded-lg border border-[var(--color-danger)] px-4 py-2 text-[var(--color-danger)]"
        >
          حذف حساب من
        </button>
      </section>

      {confirmingDelete ? (
        <div role="alertdialog" aria-modal="true" aria-labelledby="delete-heading" className="fixed inset-0 z-50 grid place-items-center bg-black/50 p-4">
          <div className="grid max-w-md gap-4 rounded-xl bg-[var(--color-surface)] p-5">
            <h2 id="delete-heading" className="font-bold">
              مطمئنی؟
            </h2>
            <p className="text-sm">این کار برگشت‌پذیر نیست. حساب و همه‌ی اطلاعات هویتی‌اش پاک می‌شود.</p>
            <div className="flex gap-2">
              <button type="button" onClick={() => void deleteAccount()} className="min-h-11 rounded-lg bg-[var(--color-danger)] px-4 py-2 text-white">
                بله، حسابم پاک شود
              </button>
              <button type="button" onClick={() => setConfirmingDelete(false)} className="min-h-11 rounded-lg border border-[var(--color-border)] px-4 py-2">
                انصراف
              </button>
            </div>
          </div>
        </div>
      ) : null}

      <p className="text-sm text-[var(--color-ink-muted)]">
        عضو از {toPersianDigits(profile.date_joined.slice(0, 4))}
      </p>
    </div>
  );
}
