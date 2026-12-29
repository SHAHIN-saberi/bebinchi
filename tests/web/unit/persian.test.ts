/**
 * Approved copy and number formatting (§16.11, C-489/C-490).
 *
 * The strings in `COPY` are normative, so the assertions here quote the
 * decision text exactly: a stray character in the empty-state sentence has
 * already been a review finding once.
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { COPY, ageBandLabel, reasonLabel, toPersianDigits } from "../../../apps/web/src/lib/persian";

describe("toPersianDigits", () => {
  test("maps every ASCII digit", () => {
    assert.equal(toPersianDigits("0123456789"), "۰۱۲۳۴۵۶۷۸۹");
  });

  test("leaves letters, punctuation and existing Persian digits alone", () => {
    assert.equal(toPersianDigits("۱۴۰۳ - abc 1403!"), "۱۴۰۳ - abc ۱۴۰۳!");
  });

  test("accepts numbers and does not add grouping", () => {
    assert.equal(toPersianDigits(1403), "۱۴۰۳");
    assert.equal(toPersianDigits(1234567), "۱۲۳۴۵۶۷");
  });

  test("keeps leading zeros, because a count of 5 is not a runtime", () => {
    assert.equal(toPersianDigits("007"), "۰۰۷");
  });
});

describe("ageBandLabel", () => {
  test("renders each approved band with Persian digits", () => {
    assert.equal(ageBandLabel("0+"), "۰+");
    assert.equal(ageBandLabel("6+"), "۶+");
    assert.equal(ageBandLabel("12+"), "۱۲+");
    assert.equal(ageBandLabel("16+"), "۱۶+");
    assert.equal(ageBandLabel("18+"), "۱۸+");
  });

  test("only the numeric part is localised", () => {
    assert.equal(ageBandLabel("12+"), "۱۲+");
    // One `+` is removed and re-appended, so a doubled `+` in bad input keeps
    // its second one instead of vanishing. The label is display-only, and the
    // stored band never leaves the API as `12++`; the test pins the behaviour
    // rather than pretending the helper sanitises input it never receives.
    assert.equal(ageBandLabel("12++"), "۱۲++");
  });

  test("an unassessed title uses the approved placeholder", () => {
    assert.equal(COPY.ageUnassessed, "نامشخص");
  });
});

describe("reasonLabel", () => {
  test("plain codes map to the approved phrases", () => {
    assert.equal(reasonLabel("popular"), "محبوب بین کاربران");
    assert.equal(reasonLabel("stage1_only"), "بر اساس سلیقه‌ی تو");
  });

  test("qualified genre and mood codes are resolved by their key", () => {
    assert.equal(reasonLabel("genre:thriller"), "هیجانی");
    assert.equal(reasonLabel("mood:tense"), "پرتنش");
  });

  test("two-hop explanation codes have readable Persian labels", () => {
    assert.equal(reasonLabel("shared_director"), "کارگردان مشترک با علاقه‌مندی‌های شما");
    assert.equal(reasonLabel("shared_genre:drama"), "ژانر مشترک با علاقه‌مندی‌های شما: درام");
    assert.equal(reasonLabel("shared_mood:warm"), "حال‌وهوای مشترک با علاقه‌مندی‌های شما: گرم و صمیمی");
  });

  test("an unknown code renders nothing rather than the raw token", () => {
    assert.equal(reasonLabel("popularity"), null);
    assert.equal(reasonLabel("genre:not_a_genre"), null);
    assert.equal(reasonLabel("mood:"), null);
  });

  test("the mood vocabulary matches the approved bucket labels", () => {
    assert.equal(reasonLabel("mood:melancholic"), "مالیخولیایی");
    assert.equal(reasonLabel("mood:hopeful"), "امیدوارکننده");
    assert.equal(reasonLabel("mood:warm"), "گرم و صمیمی");
    assert.equal(reasonLabel("mood:dark"), "تاریک");
    assert.equal(reasonLabel("mood:playful"), "بازیگوش");
    assert.equal(reasonLabel("mood:dreamlike"), "رؤیاگون");
    assert.equal(reasonLabel("mood:visceral"), "تکان‌دهنده");
  });

  test("all eighteen approved genres have a label", () => {
    const genres = [
      "action",
      "adventure",
      "animation",
      "comedy",
      "crime",
      "documentary",
      "drama",
      "fantasy",
      "horror",
      "mystery",
      "romance",
      "science_fiction",
      "thriller",
      "supernatural",
      "psychological",
      "sports",
      "musical",
      "war",
      "western",
    ];
    for (const genre of genres) {
      assert.equal(typeof reasonLabel(`genre:${genre}`), "string", genre);
    }
  });
});

describe("approved empty-state copy", () => {
  test("recommendations ends with the five-dot ellipsis exactly", () => {
    assert.equal(COPY.emptyRecommendations, "فعلا نمیدونم دیگه چی بهت پیشنهاد بدم.....");
    assert.equal([...COPY.emptyRecommendations].slice(-5).join(""), ".....");
  });

  test("comments end with the approved question", () => {
    assert.equal(COPY.emptyComments, "دیگه نظری نداریم... خودت نظری نداری؟");
  });

  test("the age-fallback warning is the approved sentence", () => {
    // The ZWNJ between «رده» and «بندی» is part of the approved sentence and
    // is written as an escape so an editor cannot silently drop it.
    assert.equal(COPY.ageFallbackWarning, "ممکن است رده\u200cبندی سنی دقیق نباشد");
  });
});
