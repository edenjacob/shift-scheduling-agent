# תוצאות ההשוואה

| מודל | סה״כ | וילסון 95% | רגילות | מקרי קצה | הבהרה או בלי תשובה |
|---|---|---|---|---|---|
| nvidia/nemotron-3-ultra-550b-a55b | 27/34 | [0.63, 0.90] | 11/13 | 10/15 | 6/6 |
| nvidia/nemotron-3.5-lightning-30b-a3b | 29/34 | [0.70, 0.94] | 11/13 | 12/15 | 6/6 |

| מודל | אמינות (80%) | זמן תגובה (10%) | מכסה (10%) | ציון משוקלל |
|---|---|---|---|---|
| nvidia/nemotron-3-ultra-550b-a55b | 3.97 | 5 (חציון 3.3 שניות) | 5 (ממוצע 2.44 בקשות) | 4.18 |
| nvidia/nemotron-3.5-lightning-30b-a3b | 4.26 | 4 (חציון 15.5 שניות) | 5 (ממוצע 2.85 בקשות) | 4.31 |

רווחי וילסון חופפים. אי אפשר לקבוע במדגם הזה שמודל אחד טוב יותר, והבחירה היא לפי זמן התגובה והמכסה, ובשוויון לפי הציון המשוקלל: nvidia/nemotron-3-ultra-550b-a55b.

## בדיקה ידנית

- nvidia/nemotron-3-ultra-550b-a55b: ציון הקוד 22 עברו, 7 נכשלו, 5 הוכרעו ידנית. אי-התאמות: 0. סה״כ 83 בקשות, 4 תקלות ספק.
- nvidia/nemotron-3.5-lightning-30b-a3b: ציון הקוד 17 עברו, 3 נכשלו, 14 הוכרעו ידנית. אי-התאמות: 0. סה״כ 97 בקשות, 2 תקלות ספק.
- לפי הבדיקה הידנית בלבד: nvidia/nemotron-3-ultra-550b-a55b 27/34 [0.63, 0.90].
- לפי הבדיקה הידנית בלבד: nvidia/nemotron-3.5-lightning-30b-a3b 29/34 [0.70, 0.94].
- לפי הבדיקה הידנית בלבד, בחירת המודל לא הייתה משתנה.

## כשלים: nvidia/nemotron-3-ultra-550b-a55b

- Q09: Did not clearly say the assignments stayed unchanged; Mentioned employee is not supported by the requested change or tool results. המציא החלפה שלא קרתה: איתי לא היה משובץ ב-5.1 בבוקר, והסידור לא השתנה.
- Q12: Required model tool call missing; No solve of the requested week after the final approved edit. עדכן את הזמינות, אבל לא בנה את הסידור מחדש, ולכן אולג נשאר משובץ במשמרת שהוא לא זמין בה.
- Q15: Required model tool call missing; No solve of the requested week after the final approved edit. עדכן את הזמינות, אבל לא בנה את הסידור מחדש, ולכן דנה נשארה משובצת בערב של 6.1 למרות שהיא לא זמינה.
- Q16: Required model tool call missing; No solve of the requested week after the final approved edit. לא נבנה סידור תקין אחרי העדכון
- Q20: Required model tool call missing; No solve of the requested week after the final approved edit. עדכן את הזמינות, אבל לא בנה את הסידור מחדש ולא בדק אותו.
- Q24: Required model tool call missing; No solve of the requested week after the final approved edit. עדכן את הזמינות, אבל לא ניסה לבנות את הסידור מחדש ולא דיווח שחסר מנהל משמרת ב-5.1.
- Q32: Explained the expected staffing shortage; Availability list contains a wrong employee. חסר מידע חשוב

## כשלים: nvidia/nemotron-3.5-lightning-30b-a3b

- Q12: Required model tool call missing; No solve of the requested week after the final approved edit. עדכן את הזמינות, אבל לא בנה את הסידור מחדש, ולכן אולג נשאר משובץ במשמרת שהוא לא זמין בה.
- Q16: Schedule outcome not clearly described; Explicit employee/date facts consistent with the recorded evidence. כתב "אין שינויים נוספים", אבל בסידור דנה ואיתי הוחלפו ביניהם והוא לא דיווח על כך.
- Q20: Required model tool call missing; No solve of the requested week after the final approved edit. לא נבדק האם הסידור תקין אחרי העדכון
- Q31: Schedule outcome not clearly described; Replacement clause contains additional unverified wording or names. יש פרט שגוי
- Q32: Explained the expected staffing shortage; Availability list contains a wrong employee. רשם שמיכל ברק לא זמינה ב-15.1 למרות שהיא זמינה, כלל את דנה פרץ בטעות, והשמיט את אולג פטרוב ויעל שחר.
