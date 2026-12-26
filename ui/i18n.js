// Языки панели. Исходные строки русские; здесь перевод: русский | украинский | английский. {} это подставляемая часть.
// Названия вакансий, компании, твои факты и тексты от ИИ не переводятся.
const LANG = (() => { try { return localStorage.getItem("jr-lang") || "ru"; } catch { return "ru"; } })();
const LOCALE = { ru: "ru-RU", uk: "uk-UA", en: "en-GB" }[LANG] || "ru-RU";

const DICT = `
Сегодня|Сьогодні|Today
Моя очередь|Моя черга|My queue
Отклики|Відгуки|Applications
Статистика|Статистика|Statistics
Профиль|Профіль|Profile
Разделы|Розділи|Sections
Письмо|Лист|Email
Кому|Кому|To
Тема|Тема|Subject
Текст|Текст|Message
Приложить резюме|Додати резюме|Attach CV
Отправить|Надіслати|Send
Закрыть|Закрити|Close
Отправлено|Відправлено|Sent
Отказ|Відмова|Rejected
Собеседование|Співбесіда|Interview
Тестовое|Тестове|Test task
Оффер|Офер|Offer
Ждём ответа|Чекаємо відповіді|Waiting
Приглашение|Запрошення|Invitation
Подтверждено письмом|Підтверджено листом|Confirmed by email
Нет связи с программой. Запусти JobRadar с ярлыка и обнови страницу.|Немає зв’язку з програмою. Запусти JobRadar з ярлика й онови сторінку.|No connection to the app. Start JobRadar from the shortcut and reload the page.
Ошибка {}|Помилка {}|Error {}
Загружаю…|Завантажую…|Loading…
Сбор|Збір|Collecting
Отбор ИИ|Відбір ШІ|AI screening
Анкеты|Анкети|Forms
подходит|підходить|a match
нет|ні|no
сомневаюсь|сумніваюся|unsure
отправлено|відправлено|sent
не подтверждено|не підтверджено|unconfirmed
ждёт тебя|чекає на тебе|needs you
не вышло|не вийшло|failed
ответ в почте|відповідь у пошті|reply received
Идёт {}|Триває {}|Running {}
Пока нечего показывать: откликов нет.|Поки нема що показувати: відгуків немає.|Nothing to show yet: no applications.
Начинаю…|Починаю…|Starting…
Прошлый запуск, {}: {}.|Попередній запуск, {}: {}.|Last run, {}: {}.
Ещё не запускал.|Ще не запускав.|Not run yet.
Останавливаюсь|Зупиняюся|Stopping
Ищу и откликаюсь|Шукаю та відгукуюся|Searching and applying
Отправлено за неделю: {}|Відправлено за тиждень: {}|Sent this week: {}
Стоп|Стоп|Stop
Найти и откликнуться|Знайти та відгукнутися|Find and apply
Текущая форма дозаполнится, новых не будет.|Поточна форма дозаповниться, нових не буде.|The current form will be finished, no new ones.
Готовы к отправке: {}|Готові до відправки: {}|Ready to send: {}
Сначала заполни|Спочатку заповни|First fill in your
. Не хватает: {}.|. Бракує: {}.|. Missing: {}.
Показать окно|Показати вікно|Show window
Взять управление|Взяти керування|Take control
Открыто окно браузера: {}. Закончи в нём.|Відкрите вікно браузера: {}. Закінчи в ньому.|A browser window is open: {}. Finish there.
Чтобы заработали графики, перезапусти JobRadar.|Щоб запрацювали графіки, перезапусти JobRadar.|Restart JobRadar to see the charts.
откликов ушло|відгуків пішло|applications sent
Всего|Усього|Total
откликов|відгуків|applications
Ответили|Відповіли|Replied
из них хорошие: {}|з них хороші: {}|positive: {}
Ждут тебя|Чекають на тебе|Waiting for you
открыть очередь|відкрити чергу|open the queue
Открыть «Мою очередь»|Відкрити «Мою чергу»|Open “My queue”
всё сделано|все зроблено|all done
Тебе ответили|Тобі відповіли|You got replies
, тестовое|, тестове|, test task
, приглашение|, запрошення|, invitation
, вопрос|, питання|, question
{}. Срок: {}|{}. Термін: {}|{}. Deadline: {}
{}. Срок в письме не указан|{}. Термін у листі не вказано|{}. No deadline in the email
Ответить|Відповісти|Reply
Открыть письмо|Відкрити лист|Open email
Сделано|Зроблено|Done
Отклики за две недели|Відгуки за два тижні|Applications, two weeks
Отклики по дням|Відгуки по днях|Applications by day
Нашёл вакансию сам|Знайшов вакансію сам|Found a job yourself?
Ссылка на вакансию|Посилання на вакансію|Job link
Добавить|Додати|Add
Компаний под наблюдением: {}, проверено за три дня: {}.|Компаній під наглядом: {}, перевірено за три дні: {}.|Companies watched: {}, checked in three days: {}.
Роль|Роль|Role
Откликов|Відгуків|Applications
Хорошие|Хороші|Positive
Пока пусто.|Поки порожньо.|Empty for now.
Что из отправленного даёт ответы. На малых числах проценты ничего не значат: выводы делай от двадцати откликов в строке.|Що з відправленого дає відповіді. На малих числах відсотки нічого не означають: висновки роби від двадцяти відгуків у рядку.|What gets replies. Percentages mean nothing on small numbers: draw conclusions from twenty applications per row.
Отклики за 30 дней|Відгуки за 30 днів|Applications, 30 days
Чем закончились: {}|Чим закінчилися: {}|Outcomes: {}
По ролям|За ролями|By role
Сколько молчат|Скільки мовчать|Time without reply
Откуда вакансии|Звідки вакансії|Job sources
Источник|Джерело|Source
Компании под наблюдением|Компанії під наглядом|Companies watched
Горячие: есть подходящие|Гарячі: є підходящі|Hot: have matches
Обычные|Звичайні|Regular
Без вакансий|Без вакансій|No openings
Ещё не проверены|Ще не перевірені|Not checked yet
Не отвечают|Не відповідають|Not responding
Разработка|Розробка|Development
Тестирование|Тестування|QA
Поддержка|Підтримка|Support
Админ и DevOps|Адмін і DevOps|Admin and DevOps
Данные|Дані|Data
Другое|Інше|Other
другое|інше|other
до 3 дней|до 3 днів|under 3 days
3–7 дней|3–7 днів|3–7 days
1–2 недели|1–2 тижні|1–2 weeks
дольше 2 недель|довше 2 тижнів|over 2 weeks
Подавал сам|Подавав сам|Applied yourself
Добавил сам|Додав сам|Added yourself
Откликнуться|Відгукнутися|Apply
Открыть в окне|Відкрити у вікні|Open in window
Да, ушло|Так, пішло|Yes, it was sent
Ответ|Відповідь|Answer
Выбери ответ|Обери відповідь|Choose an answer
Твой ответ|Твоя відповідь|Your answer
{}. Юридический вопрос, нужен твой ответ. Ждут вакансий: {}.|{}. Юридичне питання, потрібна твоя відповідь. Чекають вакансій: {}.|{}. Legal question, your answer is needed. Jobs waiting: {}.
{}. Юридический вопрос, нужен твой ответ. Ответишь один раз, дальше сам.|{}. Юридичне питання, потрібна твоя відповідь. Відповіси один раз, далі саме.|{}. Legal question, your answer is needed. Answer once, it is reused.
{}. Ждут вакансий: {}.|{}. Чекають вакансій: {}.|{}. Jobs waiting: {}.
{}. Ответишь один раз, дальше сам.|{}. Відповіси один раз, далі саме.|{}. Answer once, it is reused.
Подтвердить|Підтвердити|Confirm
Код из письма|Код із листа|Code from the email
Ввести|Ввести|Submit
Открыть сайт|Відкрити сайт|Open site
Выбрать: {}|Вибрати: {}|Select: {}
Я уже подал|Я вже подав|I already applied
Подать письмом|Подати листом|Apply by email
Убрать|Прибрати|Remove
Здесь только то, что без тебя не сделать.|Тут лише те, що без тебе не зробити.|Only things that need you.
Пусто. Всё, что можно, программа делает сама.|Порожньо. Усе, що можна, програма робить сама.|Empty. The app does everything it can by itself.
Выбрать всё|Вибрати все|Select all
Выбрано {}|Вибрано {}|Selected {}
Откликнуться: {}|Відгукнутися: {}|Apply: {}
Убрать выбранные|Прибрати вибрані|Remove selected
Проверь фильтр: {} отсеянных за неделю|Перевір фільтр: {} відсіяних за тиждень|Check the filter: {} rejected this week
Если что-то выброшено зря, верни. По этим отметкам правлю правила.|Якщо щось викинуто даремно, поверни. За цими позначками виправляю правила.|If something was rejected by mistake, restore it. These marks are used to fix the rules.
Вернуть|Повернути|Restore
Остальное верно|Решта правильно|The rest is correct
Без формы: {}|Без форми: {}|No form: {}
Подходят, но форму работодателя найти не удалось, есть только объявление на чужом сайте.|Підходять, але форму роботодавця знайти не вдалося, є лише оголошення на чужому сайті.|They match, but the employer's form was not found, only a listing on another site.
Я подал|Я подав|I applied
Дата|Дата|Date
Вакансия|Вакансія|Job
Статус|Статус|Status
Кто подал|Хто подав|Applied by
программа|програма|the app
вместе|разом|together
ты|ти|you
резюме|резюме|CV
, срок: {}|, термін: {}|, deadline: {}
просил {}|просив {}|asked {}
Написать им|Написати їм|Write to them
Ничего не нашлось.|Нічого не знайшлося.|Nothing found.
Статус: {}|Статус: {}|Status: {}
Воронка за семь дней|Воронка за сім днів|Funnel, seven days
Компания или должность|Компанія або посада|Company or title
Поиск|Пошук|Search
Все статусы|Усі статуси|All statuses
Почему остальное не ушло|Чому решта не пішла|Why the rest was not sent
Подходят, но не отправлены|Підходять, але не відправлені|Matching but not sent
Отсеяны за семь дней|Відсіяні за сім днів|Rejected in seven days
Нашёл|Знайшов|Found
Подходят|Підходять|Matching
Есть форма|Є форма|Has a form
Контакты и ссылки|Контакти та посилання|Contacts and links
Имя латиницей|Ім’я латиницею|First name (Latin)
Фамилия латиницей|Прізвище латиницею|Last name (Latin)
Почта|Пошта|Email
Телефон|Телефон|Phone
Город|Місто|City
Страна|Країна|Country
Адрес|Адреса|Address
Индекс|Індекс|Postal code
Портфолио|Портфоліо|Portfolio
Образование и опыт|Освіта та досвід|Education and experience
Вуз (по-английски)|Виш (англійською)|University (in English)
Программа|Програма|Programme
Год поступления|Рік вступу|Start year
Год выпуска|Рік випуску|Graduation year
Курс (например 2nd year)|Курс (наприклад 2nd year)|Year of study (e.g. 2nd year)
Где работаешь|Де працюєш|Employer
Должность|Посада|Job title
Работаешь с (2026-09)|Працюєш з (2026-09)|Working since (2026-09)
Лет коммерческого опыта|Років комерційного досвіду|Years of commercial experience
Английский (A2, B1, B2, C1)|Англійська (A2, B1, B2, C1)|English (A2, B1, B2, C1)
Гражданство|Громадянство|Citizenship
Какую работу ищешь (по-английски)|Яку роботу шукаєш (англійською)|What job you want (in English)
Навыки через запятую|Навички через кому|Skills, comma separated
Условия|Умови|Terms
Минимум в месяц, USD|Мінімум на місяць, USD|Minimum per month, USD
Минимум за неполный день, USD|Мінімум за неповний день, USD|Part-time minimum, USD
Минимум в час, USD|Мінімум за годину, USD|Minimum per hour, USD
Когда можешь начать|Коли можеш почати|Availability to start
Сколько отрабатывать|Скільки відпрацьовувати|Notice period
Право на работу|Право на роботу|Work authorization
Воинский учёт|Військовий облік|Military registration
Ответа ещё нет|Відповіді ще немає|No answer yet
отправлять без меня|надсилати без мене|send without asking me
Сохранить|Зберегти|Save
Удалить|Видалити|Delete
Из этого заполняются анкеты.|З цього заповнюються анкети.|Application forms are filled from this.
Языки|Мови|Languages
Факты обо мне|Факти про мене|Facts about me
ИИ пишет ответы и подправляет резюме только из этого текста и резюме.|ШІ пише відповіді та підправляє резюме лише з цього тексту й резюме.|AI writes answers and tailors the CV only from this text and your CV.
Сохранить профиль|Зберегти профіль|Save profile
Резюме|Резюме|CV
Обязателен dev.pdf. По названию вакансии берутся ещё backend, frontend, support, qa, seo, ai, data (.pdf), если они есть.|Обов’язковий dev.pdf. За назвою вакансії беруться ще backend, frontend, support, qa, seo, ai, data (.pdf), якщо вони є.|dev.pdf is required. backend, frontend, support, qa, seo, ai, data (.pdf) are picked by job title when present.
Загрузить резюме в PDF|Завантажити резюме в PDF|Upload a CV (PDF)
Переписывать резюме под каждую вакансию|Переписувати резюме під кожну вакансію|Tailor the CV to every job
Готовые ответы|Готові відповіді|Saved answers
Без ответа: {}|Без відповіді: {}|Unanswered: {}
С ответом: {}|З відповіддю: {}|Answered: {}
Подключён: читает почту, письма отправляет только по твоей кнопке.|Підключено: читає пошту, листи надсилає лише за твоєю кнопкою.|Connected: reads mail, sends only when you press the button.
Подключён на чтение. Чтобы отвечать из панели, дай ещё право на отправку.|Підключено на читання. Щоб відповідати з панелі, дай ще право на надсилання.|Connected read-only. To reply from here, also allow sending.
Разрешить отправку|Дозволити надсилання|Allow sending
Осталось дать согласие в браузере, только на чтение.|Залишилося дати згоду в браузері.|Now give consent in the browser.
Подключить Gmail|Підключити Gmail|Connect Gmail
Нужен файл доступа. В|Потрібен файл доступу. У|An access file is needed. In
включи Gmail API, затем в|увімкни Gmail API, потім у|enable the Gmail API, then in
создай OAuth client типа Desktop app и скачай JSON.|створи OAuth client типу Desktop app і завантаж JSON.|create an OAuth client of type Desktop app and download the JSON.
Файл доступа Gmail|Файл доступу Gmail|Gmail access file
Присылать итоги, вопросы и приглашения, принимать команды|Надсилати підсумки, питання й запрошення, приймати команди|Send summaries, questions and invitations, accept commands
Создай бота у @BotFather, впиши токен в файл .env рядом с программой (TELEGRAM_BOT_TOKEN=…), напиши боту /start и запусти telegram-setup.bat.|Створи бота в @BotFather, впиши токен у файл .env поруч із програмою (TELEGRAM_BOT_TOKEN=…), напиши боту /start і запусти telegram-setup.bat.|Create a bot with @BotFather, put the token into the .env file next to the app (TELEGRAM_BOT_TOKEN=…), send the bot /start and run telegram-setup.bat.
Работа программы|Робота програми|App behaviour
Показывать окно браузера во время отклика|Показувати вікно браузера під час відгуку|Show the browser window while applying
Искать вакансии, пока программа открыта|Шукати вакансії, поки програма відкрита|Search for jobs while the app is open
Отправлять отклики и по расписанию, а не только по кнопке|Надсилати відгуки й за розкладом, а не лише за кнопкою|Also apply on schedule, not only on button press
Уведомления Windows|Сповіщення Windows|Windows notifications
Пишу черновик, это до минуты…|Пишу чернетку, це до хвилини…|Writing a draft, up to a minute…
Прочитай перед отправкой: письмо уйдёт с твоей почты и отозвать его нельзя.|Прочитай перед надсиланням: лист піде з твоєї пошти, відкликати його не можна.|Read before sending: it goes from your mailbox and cannot be recalled.
Письмо отправлено.|Лист надіслано.|Email sent.
Сохранено. Уйдут в следующий запуск: {}.|Збережено. Підуть у наступний запуск: {}.|Saved. Will be sent on the next run: {}.
Сохранено.|Збережено.|Saved.
Спасибо, следующая проверка через неделю.|Дякую, наступна перевірка через тиждень.|Thanks, next check in a week.
Убрал из напоминаний.|Прибрав із нагадувань.|Removed from reminders.
Открываю окно и заполняю форму. Проверь и нажми отправку в нём.|Відкриваю вікно та заповнюю форму. Перевір і натисни надсилання в ньому.|Opening a window and filling the form. Check it and press submit there.
Отправляю. Итог будет в разделе «Сегодня».|Надсилаю. Підсумок буде в розділі «Сьогодні».|Sending. The result will be under Today.
Вернул в очередь.|Повернув у чергу.|Restored to the queue.
Окно твоё. Закончи анкету и нажми отправку, я увижу.|Вікно твоє. Закінчи анкету й натисни надсилання, я побачу.|The window is yours. Finish the form and press submit, I will notice.
Убрать из очереди: {}?|Прибрати з черги: {}?|Remove from the queue: {}?
Убрал: {}.|Прибрав: {}.|Removed: {}.
Отправляю: {}. Ход виден в разделе «Сегодня».|Надсилаю: {}. Хід видно в розділі «Сьогодні».|Sending: {}. Progress is under Today.
Удалить ответ?|Видалити відповідь?|Delete the answer?
Удалил.|Видалив.|Deleted.
Удалить {}?|Видалити {}?|Delete {}?
Открываю браузер: дай согласие на чтение почты.|Відкриваю браузер: дай згоду на доступ до пошти.|Opening the browser: give consent for mail access.
Резюме загружено.|Резюме завантажено.|CV uploaded.
Это не JSON-файл из Google Cloud.|Це не JSON-файл з Google Cloud.|This is not a JSON file from Google Cloud.
Файл принят, осталось подключить.|Файл прийнято, залишилося підключити.|File accepted, now connect.
Эта вакансия уже есть.|Ця вакансія вже є.|This job is already there.
Добавил: {}. Уйдёт в следующий запуск.|Додав: {}. Піде в наступний запуск.|Added: {}. Will be sent on the next run.
Ввожу код.|Вводжу код.|Entering the code.
Профиль сохранён.|Профіль збережено.|Profile saved.
имя|ім’я|first name
фамилия|прізвище|last name
почта|пошта|email
телефон|телефон|phone
город|місто|city
уровень английского|рівень англійської|English level
навыки|навички|skills
факты обо мне|факти про мене|facts about me
резюме dev.pdf|резюме dev.pdf|dev.pdf CV
ИИ (Codex CLI)|ШІ (Codex CLI)|AI (Codex CLI)
Отправлено {}|Відправлено {}|Sent {}
подходящих найдено {}|підходящих знайдено {}|matches found {}
новых вакансий {}|нових вакансій {}|new jobs {}
вопросов к тебе {}|питань до тебе {}|questions for you {}
ждут тебя {}|чекають на тебе {}|waiting for you {}
ИИ не отвечает (возможно, исчерпан лимит), ждут проверки {}|ШІ не відповідає (можливо, вичерпано ліміт), чекають на перевірку {}|AI is not answering (the limit may be used up), waiting for a check {}
Остановлено. {}|Зупинено. {}|Stopped. {}
все сайты недавно прочитаны: загляни через несколько часов|усі сайти нещодавно прочитані: зазирни за кілька годин|all sites were read recently: check back in a few hours
Собираю вакансии…|Збираю вакансії…|Collecting jobs…
Дособираю новые вакансии…|Дозбираю нові вакансії…|Collecting the remaining new jobs…
Дочитываю сайты вакансий…|Дочитую сайти вакансій…|Finishing job boards…
Проверяю компании: {} из {} с, проверено {}|Перевіряю компанії: {} з {} с, перевірено {}|Checking companies: {} of {} s, done {}
ИИ проверяет вакансии: {} из {}, подходит {}|ШІ перевіряє вакансії: {} з {}, підходить {}|AI is checking jobs: {} of {}, matches {}
Ищу формы работодателей…|Шукаю форми роботодавців…|Looking for application forms…
Проверяю ссылки Google: {} из {}|Перевіряю посилання Google: {} з {}|Checking Google links: {} of {}
Убираю закрытые вакансии…|Прибираю закриті вакансії…|Removing closed jobs…
Проверяю, не закрылись ли вакансии: {}|Перевіряю, чи не закрилися вакансії: {}|Checking for closed jobs: {}
Откликаюсь {} из {}: {}|Відгукуюся {} з {}: {}|Applying {} of {}: {}
Читаю ответы в почте…|Читаю відповіді в пошті…|Reading replies…
Открываю анкету|Відкриваю анкету|Opening the form
Заполняю анкету|Заповнюю анкету|Filling the form
Заполняю: {}|Заповнюю: {}|Filling: {}
Отправляю, жду ответа сайта|Надсилаю, чекаю відповіді сайту|Sending, waiting for the site
Пишу под эту вакансию: {}|Пишу під цю вакансію: {}|Writing for this job: {}
пройди капчу|пройди капчу|solve the captcha
нажми отправку на сайте|натисни надсилання на сайті|press submit on the site
ИИ: {}|ШІ: {}|AI: {}
ИИ не уверен: {}|ШІ не впевнений: {}|AI unsure: {}
ИИ решил, что не подходит|ШІ вирішив, що не підходить|AI says it does not fit
ИИ не уверен|ШІ не впевнений|AI unsure
нужен опыт|потрібен досвід|experience required
не взять из Украины|не взяти з України|not open to Ukraine
старая вакансия|стара вакансія|old posting
не IT|не IT|not IT
уже подано|уже подано|already applied
вакансия закрыта|вакансія закрита|job closed
нужен код из письма|потрібен код із листа|email code needed
уйдут в следующий запуск|підуть у наступний запуск|go out on the next run
ждут твоего ответа|чекають на твою відповідь|waiting for your answer
сайт просит капчу|сайт просить капчу|site asks for a captcha
нужен ты: сайт не пускает программу или она не уверена|потрібен ти: сайт не пускає програму або вона не впевнена|needs you: the site blocks the app or it is unsure
только вручную|лише вручну|manual only
сайт не подтвердил отправку|сайт не підтвердив надсилання|submission not confirmed
форма не заполнилась|форма не заповнилася|form was not filled
есть только на агрегаторе, формы нет|є лише на агрегаторі, форми немає|only on an aggregator, no form
Сайт прислал код на почту. Введи его, и отклик уйдёт.|Сайт надіслав код на пошту. Введи його, і відгук піде.|The site emailed a code. Enter it to send the application.
Кнопку «Отправить» нажал, но сайт не подтвердил. Если на почте есть письмо, значит ушло.|Кнопку «Надіслати» натиснуто, але сайт не підтвердив. Якщо на пошті є лист, значить пішло.|Submit was pressed but not confirmed. If there is an email, it went through.
Сайт просит капчу. Открою окно с заполненной формой, капчу пройдёшь ты.|Сайт просить капчу. Відкрию вікно із заповненою формою, капчу пройдеш ти.|The site asks for a captcha. I will open the filled form, you solve it.
Форма не заполнилась. Открою её в окне.|Форма не заповнилася. Відкрию її у вікні.|The form was not filled. I will open it in a window.
Подать можно только на сайте.|Подати можна лише на сайті.|You can only apply on the site.
Сайт просил код из письма, а его не ввели. Открою форму ещё раз.|Сайт просив код із листа, а його не ввели. Відкрию форму ще раз.|The email code was not entered. I will open the form again.
Не уверен, что подходит: {}.|Не впевнений, що підходить: {}.|Not sure it fits: {}.
Не уверен, что подходит. Посмотри и реши.|Не впевнений, що підходить. Подивись і виріши.|Not sure it fits. Look and decide.
Форма заполнена, проверь и отправь.|Форма заповнена, перевір і надішли.|The form is filled, check and send.
Компания не указана|Компанію не вказано|Company not stated
Адрес впиши сам: в письмах и объявлении живого адреса нет.|Адресу впиши сам: у листах та оголошенні живої адреси немає.|Enter the address yourself: none found in emails or the posting.
впиши один настоящий адрес получателя|впиши одну справжню адресу отримувача|enter one real recipient address
на этот адрес ответы не читают|на цю адресу відповіді не читають|this address does not accept replies
нужны тема и текст|потрібні тема й текст|subject and text are required
в тексте остались [скобки]: впиши туда своё|у тексті залишилися [дужки]: впиши туди своє|the text still has [placeholders]: fill them in
это письмо только что отправлено|цей лист щойно надіслано|this email was just sent
программа,|програма,|the app,
ты,|ти,|you,
{}/мес|{}/міс|{}/mo
стандартная стипендия|стандартна стипендія|standard stipend
Отклик (из письма)|Відгук (з листа)|Application (from email)
Отклики по дням: {}|Відгуки по днях: {}|Applications by day: {}
формы на странице нет: подаёшь на сайте работодателя|форми на сторінці немає: подаєш на сайті роботодавця|no form on the page: apply on the employer's site
сайт не пускает программу: подай сам, это 2 минуты|сайт не пускає програму: подай сам, це 2 хвилини|the site blocks the app: apply yourself, it takes 2 minutes
нужен аккаунт на сайте работодателя|потрібен акаунт на сайті роботодавця|an account on the employer's site is required
офис без remote: {}|офіс без remote: {}|office, not remote: {}
офис в другом городе: {}|офіс в іншому місті: {}|office in another city: {}
офис/гибрид: {}|офіс/гібрид: {}|office/hybrid: {}
офис/гибрид по описанию: {}|офіс/гібрид за описом: {}|office/hybrid per description: {}
страна в заголовке: {}|країна в заголовку: {}|country in title: {}
remote только для: {}|remote лише для: {}|remote only for: {}
локация: {}|локація: {}|location: {}
опыт {}+ лет|досвід {}+ років|{}+ years required
гибрид/офис в заголовке|гібрид/офіс у заголовку|hybrid/office in title
сеньорный заголовок|сеньйорний заголовок|senior title
сеньорный/управленческий заголовок|сеньйорний/керівний заголовок|senior or management title
уровень выше джуна в заголовке|рівень вище джуна в заголовку|above junior level
не IT-роль|не IT-роль|not an IT role
компания в чёрном списке|компанія в чорному списку|blocked company
лимит на компанию за день|ліміт на компанію за день|daily company limit
лимит на компанию за неделю|ліміт на компанію за тиждень|weekly company limit
прервано, нужен повтор|перервано, потрібен повтор|interrupted, retry needed
заполнено, режим без отправки|заповнено, режим без надсилання|filled, not sent (fill-only mode)
сбой при заполнении, повторю в следующий запуск|збій під час заповнення, повторю в наступний запуск|filling failed, will retry next run
нужен ответ: {}|потрібна відповідь: {}|answer needed: {}
не подходит: {}|не підходить: {}|does not fit: {}
ошибка: {}|помилка: {}|error: {}
Согласие на обработку персональных данных / privacy notice (обычно чекбокс или Yes)|Згода на обробку персональних даних / privacy notice (зазвичай чекбокс або Yes)|Consent to personal data processing / privacy notice (usually a checkbox or Yes)
Согласие на рассылки / маркетинговые сообщения (по умолчанию не соглашаюсь)|Згода на розсилки / маркетингові повідомлення (типово не погоджуюся)|Consent to marketing messages (declined by default)
Хранить мои данные для будущих вакансий (talent pool)|Зберігати мої дані для майбутніх вакансій (talent pool)|Keep my data for future openings (talent pool)
Подтверждаю, что информация верна / terms and conditions|Підтверджую, що інформація правдива / terms and conditions|I confirm the information is correct / terms and conditions
Согласны пройти background / reference check?|Згодні пройти background / reference check?|Agree to a background / reference check?
Были ли судимости?|Чи були судимості?|Any criminal record?
Готовы подписать NDA?|Готові підписати NDA?|Willing to sign an NDA?
Пол / гендер (EEO, можно Decline to self-identify)|Стать / гендер (EEO, можна Decline to self-identify)|Gender (EEO, may decline)
Раса / этничность (EEO, можно Decline)|Раса / етнічність (EEO, можна Decline)|Race / ethnicity (EEO, may decline)
Статус ветерана США (EEO)|Статус ветерана США (EEO)|US veteran status (EEO)
Инвалидность (EEO, можно Decline)|Інвалідність (EEO, можна Decline)|Disability (EEO, may decline)
Другие вопросы о разнообразии: ориентация, сообщества (EEO, можно Decline)|Інші питання про різноманіття: орієнтація, спільноти (EEO, можна Decline)|Other diversity questions (EEO, may decline)
Готовы к релокации?|Готові до релокації?|Willing to relocate?
Интернет и резерв при отключениях света|Інтернет і резерв під час відключень світла|Internet and power backup
Свой ноутбук/техника?|Свій ноутбук/техніка?|Own laptop/equipment?
Воинский учёт / бронирование (украинские компании)|Військовий облік / бронювання (українські компанії)|Military registration (Ukrainian companies)
Ник в Telegram|Нік у Telegram|Telegram handle
Домашний адрес (улица, дом)|Домашня адреса (вулиця, будинок)|Home address
Почтовый индекс|Поштовий індекс|Postal code
Работали/подавались в эту компанию раньше? (обычно No)|Працювали/подавалися в цю компанію раніше? (зазвичай No)|Worked or applied here before? (usually No)
Есть родственники в компании? (обычно No)|Є родичі в компанії? (зазвичай No)|Relatives at the company? (usually No)
не удалось прочитать страницу: {}|не вдалося прочитати сторінку: {}|could not read the page: {}
Добавил в «Мою очередь»: открой сайт и подай сам.|Додав у «Мою чергу»: відкрий сайт і подай сам.|Added to My queue: open the site and apply yourself.
Вернул в «Мою очередь»: открой сайт и подай сам.|Повернув у «Мою чергу»: відкрий сайт і подай сам.|Back in My queue: open the site and apply yourself.
Вернул в очередь, уйдёт в следующий запуск.|Повернув у чергу, піде в наступний запуск.|Back in the queue, goes out on the next run.
На эту вакансию отклик уже уходил.|На цю вакансію відгук уже надсилався.|An application to this job was already sent.
добавил ты: подай на сайте|додав ти: подай на сайті|added by you: apply on the site
добавил ты|додав ти|added by you
ты подтвердил|ти підтвердив|confirmed by you
JobRadar: прогон закончен|JobRadar: запуск завершено|JobRadar: run finished
Сбой: {}|Збій: {}|Problem: {}
Ответить на вопросы|Відповісти на питання|Answer questions
Что ждёт меня|Що чекає на мене|What needs me
Тестовое задание: {}|Тестове завдання: {}|Test task: {}
Приглашение: {}|Запрошення: {}|Invitation: {}
Срок: {}|Термін: {}|Deadline: {}
в письме не указан|у листі не вказано|not stated in the email
JobRadar: нужен код из письма|JobRadar: потрібен код із листа|JobRadar: email code needed
{}: введи код в панели|{}: введи код у панелі|{}: enter the code in the panel
{} прислал код на почту.|{} надіслав код на пошту.|{} emailed a code.
Ответь на это сообщение кодом, и отклик уйдёт. Жду 15 минут.|Відповідай на це повідомлення кодом, і відгук піде. Чекаю 15 хвилин.|Reply to this message with the code and the application will be sent. Waiting 15 minutes.
Команды:|Команди:|Commands:
/go найти и откликнуться|/go знайти та відгукнутися|/go find and apply
/stop остановить|/stop зупинити|/stop stop
/ask вопросы работодателей|/ask питання роботодавців|/ask employers' questions
/todo что ждёт меня|/todo що чекає на мене|/todo what needs me
/status что сейчас происходит|/status що зараз відбувається|/status what is going on
Не получилось. Открой панель JobRadar на компьютере.|Не вийшло. Відкрий панель JobRadar на комп’ютері.|That failed. Open the JobRadar panel on your computer.
Поздно: форма уже закрылась. Подай ещё раз из очереди.|Пізно: форма вже закрилася. Подай ще раз із черги.|Too late: the form is closed. Apply again from the queue.
Запускаю. Пришлю итог, когда закончу.|Запускаю. Надішлю підсумок, коли закінчу.|Starting. I will send a summary when done.
Уже работаю.|Уже працюю.|Already running.
Останавливаюсь: закончу текущую форму и пришлю итог.|Зупиняюся: закінчу поточну форму й надішлю підсумок.|Stopping: I will finish the current form and send a summary.
Этот вопрос уже закрыт.|Це питання вже закрите.|That question is already closed.
Ничего не ждёт.|Нічого не чекає.|Nothing is waiting.
Открыть|Відкрити|Open
Записал: подано.|Записав: подано.|Noted: applied.
Убрал.|Прибрав.|Removed.
Вопросов нет.|Питань немає.|No questions.
Ждёт вакансий: {}. Всего вопросов: {}.|Чекає вакансій: {}. Усього питань: {}.|Jobs waiting: {}. Questions in total: {}.
{} спрашивает:|{} питає:|{} asks:
Твой прошлый ответ: {}. Подтвердить?|Твоя минула відповідь: {}. Підтвердити?|Your previous answer: {}. Confirm?
Ответь на это сообщение текстом.|Відповідай на це повідомлення текстом.|Reply to this message with text.
Ответь на это сообщение текстом. Нужен точный вариант из списка на сайте, проще ответить в панели.|Відповідай на це повідомлення текстом. Потрібен точний варіант зі списку на сайті, простіше відповісти в панелі.|Reply with text. An exact option from the site's list is needed, it is easier in the panel.
Не сохранил: {}|Не зберіг: {}|Not saved: {}
Сохранил.|Зберіг.|Saved.
Сохранил. Вакансий снова в очереди: {}, уйдут в следующий запуск.|Зберіг. Вакансій знову в черзі: {}, підуть у наступний запуск.|Saved. Jobs back in the queue: {}, they go out on the next run.
Сейчас ничего не делаю. Прошлый запуск: {}.|Зараз нічого не роблю. Попередній запуск: {}.|Idle. Last run: {}.
Ещё не запускался.|Ще не запускався.|Not run yet.
Локация|Локація|Location
Опыт|Досвід|Experience
ИИ|ШІ|AI
Всё разобрано|Усе розібрано|All clear
Отменить|Скасувати|Undo
Убрал из очереди.|Прибрав із черги.|Removed from the queue.
Вернул.|Повернув.|Restored.
отменить уже нельзя: вставь ссылку в «Нашёл вакансию сам»|скасувати вже не можна: встав посилання в «Знайшов вакансію сам»|too late to undo: paste the link into "Found a job yourself"
Отбирает вакансии и пишет ответы. Выбери, что у тебя есть.|Відбирає вакансії та пише відповіді. Обери, що в тебе є.|Screens jobs and writes answers. Pick what you have.
Подключён.|Підключено.|Connected.
Не подключён. {}|Не підключено. {}|Not connected. {}
Поставь Node.js, выполни npm install -g @openai/codex и codex login.|Встанови Node.js, виконай npm install -g @openai/codex і codex login.|Install Node.js, run npm install -g @openai/codex and codex login.
Войди в Claude Code (команда /login) или впиши ANTHROPIC_API_KEY в файл .env рядом с программой.|Увійди в Claude Code (команда /login) або впиши ANTHROPIC_API_KEY у файл .env поруч із програмою.|Sign in to Claude Code (/login) or put ANTHROPIC_API_KEY into the .env file next to the app.
Получи ключ на aistudio.google.com и впиши GEMINI_API_KEY в файл .env рядом с программой.|Отримай ключ на aistudio.google.com і впиши GEMINI_API_KEY у файл .env поруч із програмою.|Get a key at aistudio.google.com and put GEMINI_API_KEY into the .env file next to the app.
ИИ (Claude)|ШІ (Claude)|AI (Claude)
ИИ (ключ Gemini)|ШІ (ключ Gemini)|AI (Gemini key)
Какие вакансии искать|Які вакансії шукати|Which jobs to look for
Фильтры|Фільтри|Filters
Поддержка и админ|Підтримка та адмін|Support and admin
Только где прямо написано junior, intern или без опыта|Лише де прямо написано junior, intern або без досвіду|Only where it says junior, intern or no experience
Без опыта, а до года только в разработке и SEO|Без досвіду, а до року лише в розробці та SEO|No experience, or up to one year in development and SEO only
Ещё и где уровень не указан|Ще й де рівень не вказано|Also where no level is stated
Ещё и где просят до 2 лет опыта|Ще й де просять до 2 років досвіду|Also where up to 2 years are asked
Роли (ничего не отмечено: все)|Ролі (нічого не позначено: всі)|Roles (none ticked: all)
Уровень|Рівень|Level
Ещё|Ще|More
Брать офис и гибрид в моём городе (иначе только удалённо)|Брати офіс і гібрид у моєму місті (інакше лише віддалено)|Include office and hybrid in my city (otherwise remote only)
Брать вакансии, где просят английский C1|Брати вакансії, де просять англійську C1|Include jobs asking for C1 English
Компании, куда не отправлять, через запятую|Компанії, куди не надсилати, через кому|Companies to skip, comma separated
Сохранить фильтры|Зберегти фільтри|Save filters
Фильтры сохранены. Отсеянное за две недели перепроверяю.|Фільтри збережено. Відсіяне за два тижні перевіряю заново.|Filters saved. Rechecking jobs rejected in the last two weeks.
Удалённо из Украины|Віддалено з України|Remote from Ukraine
роль не из выбранных|роль не з вибраних|role not selected
нет прямого признака джуна|немає прямої ознаки джуна|not explicitly junior
Не IT|Не IT|Non-IT
Электроника и радио|Електроніка та радіо|Electronics and radio
Экономика, финансы, бухгалтерия|Економіка, фінанси, бухгалтерія|Economics, finance, accounting
Маркетинг и контент|Маркетинг і контент|Marketing and content
Дизайн|Дизайн|Design
Операции, проекты, HR, логистика|Операції, проєкти, HR, логістика|Operations, projects, HR, logistics
Электроника|Електроніка|Electronics
Экономика|Економіка|Economics
Маркетинг|Маркетинг|Marketing
Операции|Операції|Operations
Всё IT (все пять ролей сразу)|Усе IT (усі п'ять ролей одразу)|All IT (all five roles at once)
ИИ-автоматизация (n8n, агенты)|ШІ-автоматизація (n8n, агенти)|AI automation (n8n, agents)
WordPress и сайты|WordPress і сайти|WordPress and websites
No-code и CRM|No-code і CRM|No-code and CRM
Unity и геймдев|Unity і геймдев|Unity and game development
Техподдержка SaaS|Техпідтримка SaaS|SaaS technical support
Контент и SEO-контент|Контент і SEO-контент|Content and SEO content
Линкбилдинг и аутрич|Лінкбілдинг і аутрич|Link building and outreach
PPC и маркетинг-ассистент|PPC і маркетинг-асистент|PPC and marketing assistant
Виртуальный ассистент|Віртуальний асистент|Virtual assistant
Контроль качества ИИ и данных (постоянная работа)|Контроль якості ШІ та даних (постійна робота)|AI and data quality (permanent work)
Маркетинг и контент (широко)|Маркетинг і контент (широко)|Marketing and content (broad)
ИИ не справился, это общий шаблон: допиши пару слов об этой вакансии.|ШІ не впорався, це загальний шаблон: допиши кілька слів про цю вакансію.|The AI failed, this is a generic template: add a few words about this job.
Свои должности|Свої посади|Custom titles
Свои названия должностей, через запятую (на английском и украинском)|Свої назви посад, через кому (англійською та українською)|Your own job titles, comma separated (English and Ukrainian)
Ничего не отмечено и поле пустое: все IT-роли.|Нічого не позначено і поле порожнє: усі IT-ролі.|Nothing ticked and the field empty: all IT roles.
Города, где готов на офис или гибрид, через запятую (пусто: только удалённо; «Україна»: любой город)|Міста, де готовий на офіс або гібрид, через кому (порожньо: лише віддалено; «Україна»: будь-яке місто)|Cities where office or hybrid is fine, comma separated (empty: remote only; "Україна": any city)
Слова, с которыми вакансию не брать, через запятую|Слова, з якими вакансію не брати, через кому|Words that exclude a job, comma separated
Не старше, дней|Не старші, днів|Not older than, days
стоп-слово в названии: {}|стоп-слово в назві: {}|excluded word in title: {}
Сеньорные должности|Сеньйорні посади|Senior positions
Руководящие должности|Керівні посади|Management positions
Уровень выше джуна в названии (middle, II, consultant)|Рівень вище джуна в назві (middle, II, consultant)|Above junior in the title (middle, II, consultant)
Требования опыта в тексте|Вимоги досвіду в тексті|Experience requirements in the text
Офис и гибрид (кроме своих городов)|Офіс і гібрид (крім своїх міст)|Office and hybrid (except your cities)
Вакансии только для других стран|Вакансії лише для інших країн|Jobs for other countries only
Нужно гражданство или допуск другой страны|Потрібне громадянство або допуск іншої країни|Requires another citizenship or clearance
Английский C1 и выше|Англійська C1 і вище|English C1 and above
Другие языки (немецкий, польский и т. д.)|Інші мови (німецька, польська тощо)|Other languages (German, Polish etc.)
Не IT (кроме выбранных направлений)|Не IT (крім вибраних напрямів)|Non-IT (except chosen fields)
Разметка данных и микрозадачи|Розмітка даних і мікрозадачі|Data labelling and micro tasks
Студенческие программы одной страны|Студентські програми однієї країни|Single-country student programmes
Платное «обучение с трудоустройством»|Платне «навчання з працевлаштуванням»|Paid "training with placement"
Не брать|Не брати|Exclude
Брать только если есть|Брати лише якщо є|Only if contains
Брать всегда|Брати завжди|Always take
в названии|у назві|in title
в тексте|у тексті|in text
в компании|у компанії|in company
в месте|у місці|in location
слова через запятую или /регулярное выражение/|слова через кому або /регулярний вираз/|comma separated words or /regular expression/
слова|слова|words
Что отсеивать (сними галочку, чтобы такие брать)|Що відсіювати (зніми галочку, щоб такі брати)|What to filter out (untick to keep such jobs)
Свои правила|Свої правила|Your own rules
Пожелания своими словами (их читает ИИ)|Побажання своїми словами (їх читає ШІ)|Wishes in your own words (read by the AI)
Например: только продуктовые компании, без казино и крипты, интересен embedded|Наприклад: лише продуктові компанії, без казино і крипти, цікавить embedded|For example: product companies only, no casino or crypto, interested in embedded
Отбирать мягче: если сомневается, откликаться|Відбирати м’якше: якщо сумнівається, відгукуватися|Be lenient: apply when in doubt
Посмотреть, что изменится|Подивитися, що зміниться|Preview changes
Считаю по вакансиям за неделю…|Рахую по вакансіях за тиждень…|Counting over last week's jobs…
Прошло бы правила за неделю: примерно {}, сейчас {}.|Пройшло б правила за тиждень: приблизно {}, зараз {}.|Would pass the rules per week: about {}, now {}.
Добавились бы, например:|Додалися б, наприклад:|Would be added, for example:
своё правило: не брать {}|своє правило: не брати {}|own rule: exclude {}
своё правило: нет обязательных слов|своє правило: немає обов’язкових слів|own rule: required words missing
Сайты с аккаунтом|Сайти з акаунтом|Sites with your account
Нажми «Войти», войди сам в открывшемся окне и закрой его. Пароль программа не видит и не хранит. Под аккаунтом она сама ничего не нажимает.|Натисни «Увійти», увійди сам у вікні, що відкриється, і закрий його. Пароль програма не бачить і не зберігає. Під акаунтом вона сама нічого не натискає.|Press Sign in, sign in yourself in the window that opens and close it. The app never sees or stores your password and clicks nothing on its own under your account.
Окно входа открывалось {}|Вікно входу відкривалося {}|Sign-in window opened {}
Не подключён|Не підключено|Not connected
Войти|Увійти|Sign in
Войти заново|Увійти заново|Sign in again
Выйти|Вийти|Sign out
Заполнить анкету|Заповнити анкету|Fill in the form
Открываю окно. Войди сам и закрой его.|Відкриваю вікно. Увійди сам і закрий його.|Opening a window. Sign in and close it.
Выхожу.|Виходжу.|Signing out.
Открываю в окне программы. Дальше ты; закончишь, закрой окно.|Відкриваю у вікні програми. Далі ти; закінчиш, закрий вікно.|Opening in the app window. Over to you; close it when done.
Отключить|Відключити|Disconnect
Отключил.|Відключив.|Disconnected.
Официальный доступ площадок|Офіційний доступ майданчиків|Official platform access
Откроется страница площадки, ты разрешаешь доступ сам. Пароль программа не видит. С Himalayas берёт прямые ссылки на анкеты работодателей.|Відкриється сторінка майданчика, ти сам дозволяєш доступ. Пароль програма не бачить. З Himalayas бере прямі посилання на анкети роботодавців.|The platform's own page opens and you grant access. The app never sees your password. From Himalayas it takes direct links to employers' forms.
Подключён|Підключено|Connected
Подключить {}|Підключити {}|Connect {}
Открываю страницу площадки в браузере: разреши доступ.|Відкриваю сторінку майданчика в браузері: дозволь доступ.|Opening the platform's page in your browser: allow access.
Откликнуться на Djinni|Відгукнутися на Djinni|Apply on Djinni
Djinni: проверь письмо и отправь|Djinni: перевір лист і надішли|Djinni: check the letter and send
Резюме на Djinni|Резюме на Djinni|CV on Djinni
Зарплата, $ в месяц: от {} до {}|Зарплата, $ на місяць: від {} до {}|Salary, $ per month: from {} to {}
Прочитай перед отправкой: отклик уйдёт рекрутеру от твоего имени.|Прочитай перед надсиланням: відгук піде рекрутеру від твого імені.|Read before sending: the application goes to the recruiter in your name.
Отклик отправлен.|Відгук надіслано.|Application sent.
это не вакансия Djinni|це не вакансія Djinni|not a Djinni job
на эту вакансию ты уже откликался на Djinni|на цю вакансію ти вже відгукувався на Djinni|you already applied to this job on Djinni
отклик уже отправлен или вакансии нет|відгук уже надіслано або вакансії немає|already sent or the job is gone
ответь на все вопросы работодателя|дай відповідь на всі питання роботодавця|answer all of the employer's questions
Убрать вакансию|Прибрати вакансію|Remove this job
Убрать вакансии: {}|Прибрати вакансії: {}|Remove jobs: {}
Показывать браузер|Показувати браузер|Show the browser
только чтение|лише читання|read only
вход в окне|вхід у вікні|signed in via window
✕ Убрать|✕ Прибрати|✕ Remove
Вопрос пропадёт вместе с вакансией|Питання зникне разом із вакансією|The question goes away together with the job
✕ Убрать все вопросы вместе с вакансиями: {}|✕ Прибрати всі питання разом із вакансіями: {}|✕ Remove all questions with their jobs: {}
Откликнуться на всё: {}|Відгукнутися на все: {}|Apply to all: {}
Очередь Djinni пройдена.|Чергу Djinni пройдено.|Djinni queue done.
Пропустить|Пропустити|Skip
переподключи|перепідключи|reconnect
Нужно новое право: отключи и подключи заново|Потрібне нове право: відключи й підключи заново|A new permission is needed: disconnect and connect again
Черновик ИИ: проверь и подтверди|Чернетка ШІ: перевір і підтверди|AI draft: check and confirm
Подтвердить все черновики: {}|Підтвердити всі чернетки: {}|Confirm all drafts: {}
Подтвердить все черновики: {}?|Підтвердити всі чернетки: {}?|Confirm all drafts: {}?
Сначала прочитай их.|Спочатку прочитай їх.|Read them first.
Сохранено ответов: {}.|Збережено відповідей: {}.|Answers saved: {}.
Автопилот: без подтверждений, ИИ сам отвечает на вопросы и отправляет|Автопілот: без підтверджень, ШІ сам відповідає на питання і надсилає|Autopilot: no confirmations, AI answers the questions and sends
отклик на DOU под твоим аккаунтом|відгук на DOU під твоїм акаунтом|apply on DOU with your account
Открыть форму:|Відкрити форму:|Open the form:
Откликов в одну компанию, не больше (0: без лимита)|Відгуків в одну компанію, не більше (0: без ліміту)|Applications per company, at most (0: no limit)
в эту компанию уже хватит откликов|у цю компанію вже досить відгуків|enough applications to this company
Написать письмо|Написати лист|Write a letter
Скопировать|Скопіювати|Copy
Письмо скопировано.|Лист скопійовано.|Letter copied.
Не получилось скопировать: нажми Ctrl+C.|Не вдалося скопіювати: натисни Ctrl+C.|Could not copy: press Ctrl+C.
Прочитай, скопируй и вставь в форму отклика сам.|Прочитай, скопіюй і встав у форму відгуку сам.|Read it, copy it and paste it into the application form yourself.
Найдено|Знайдено|Found
Прошли правила|Пройшли правила|Passed the rules
Подходят по ИИ|Підходять за ШІ|Approved by AI
Подходят, только что найдены|Підходять, щойно знайдені|Good matches just found
Подходящие вакансии появятся здесь сразу, как их одобрит ИИ.|Відповідні вакансії з’являться тут одразу, щойно їх схвалить ШІ.|Good matches appear here as soon as the AI approves them.
И ещё: {}|І ще: {}|And more: {}
Последние решения|Останні рішення|Latest decisions
только что|щойно|just now
{} мин назад|{} хв тому|{} min ago
{} ч назад|{} год тому|{} h ago
Подходящие вакансии по дням|Відповідні вакансії за днями|Good matches per day
Подходящие вакансии за две недели|Відповідні вакансії за два тижні|Good matches in two weeks
Прошли и правила, и ИИ. Каждая посчитана один раз, в день первого одобрения.|Пройшли і правила, і ШІ. Кожну пораховано один раз, у день першого схвалення.|Passed both the rules and the AI. Each one is counted once, on the day it was first approved.
Пока нечего показывать: подходящих ещё не было.|Поки нічого показувати: відповідних ще не було.|Nothing to show yet: no good matches so far.
По дням|За днями|By day
Подошло|Підійшло|Approved
Убрал ты|Прибрав ти|Removed by you
свежая, {}|свіжа, {}|fresh, {}
нашлась недавно, {}|знайшлася нещодавно, {}|found recently, {}
меньше часа|менше години|under an hour
{} ч|{} год|{} h
{} дн.|{} дн.|{} days
сегодня|сьогодні|today
вчера|вчора|yesterday
подходит по стеку: {}|підходить за стеком: {}|matches your stack: {}
Открыть и скопировать письмо|Відкрити й скопіювати лист|Open and copy the letter
Скопировать письмо|Скопіювати лист|Copy the letter
Прочитать письмо|Прочитати лист|Read the letter
Письмо пишется…|Лист пишеться…|Writing the letter…
Письмо готово.|Лист готовий.|The letter is ready.
Подано|Подано|Submitted
В окне {}|У вікні {}|In the {} window
Открыть под твоим аккаунтом в окне JobRadar|Відкрити під твоїм акаунтом у вікні JobRadar|Open with your account in the JobRadar window
Отметил поданным.|Позначив поданим.|Marked as submitted.
Отменил, вакансия снова в очереди.|Скасував, вакансія знову в черзі.|Undone, the job is back in the queue.
Письмо скопировано. Подашь, вернись и нажми «Подано».|Лист скопійовано. Подаси, повернися й натисни «Подано».|Letter copied. Once you apply, come back and press “Submitted”.
Открыл сайт. Подашь, вернись и нажми «Подано».|Відкрив сайт. Подаси, повернися й натисни «Подано».|Site opened. Once you apply, come back and press “Submitted”.
Сайт открыл, а скопировать не вышло: нажми «Скопировать письмо».|Сайт відкрив, а скопіювати не вийшло: натисни «Скопіювати лист».|The site is open but copying failed: press “Copy the letter”.
Письмо скопировано, но в нём остались [скобки]: впиши туда своё.|Лист скопійовано, але в ньому лишилися [дужки]: впиши туди своє.|Letter copied, but it still has [brackets]: fill them in yourself.
Не получилось скопировать: открой «Прочитать письмо».|Не вдалося скопіювати: відкрий «Прочитати лист».|Could not copy: open “Read the letter”.
выбрать вакансию|вибрати вакансію|pick a job
открыть|відкрити|open
подано|подано|submitted
убрать|прибрати|remove
Сначала открой вакансию: O.|Спочатку відкрий вакансію: O.|Open the job first: O.
Пора напомнить о себе: {}|Час нагадати про себе: {}|Time to follow up: {}
Ответа пока нет. Программа пишет только текст, отправляешь ты.|Відповіді поки немає. Програма пише лише текст, надсилаєш ти.|No reply yet. The app only writes the text, you send it.
Отклик ушёл {} дн. назад|Відгук пішов {} дн. тому|Applied {} days ago
Отправил|Надіслав|I sent it
Не нужно|Не потрібно|Not needed
Текст скопирован. Отправишь, нажми «Отправил».|Текст скопійовано. Надішлеш, натисни «Надіслав».|Text copied. Once you send it, press “I sent it”.
Не получилось скопировать: открой «Текст» и скопируй сам.|Не вдалося скопіювати: відкрий «Текст» і скопіюй сам.|Could not copy: open “Message” and copy it yourself.
Отметил, больше не напоминаю.|Позначив, більше не нагадую.|Noted, no more reminders.
ИИ не написал письмо|ШІ не написав лист|The AI did not write the letter
Поиск сорвался: похоже, пропадал интернет. Ответило: {}. Когда связь появится, запусти поиск ещё раз.|Пошук зірвався: схоже, зникав інтернет. Відповіло: {}. Коли зв’язок з’явиться, запусти пошук ще раз.|The search failed: the internet connection seems to have dropped. Responded: {}. Run the search again once you are back online.
компаний {} из {}|компаній {} з {}|companies {} of {}
сайтов вакансий {} из {}|сайтів вакансій {} з {}|job sites {} of {}
`;

const EXACT = new Map(), PATTERNS = [];
if (LANG !== "ru") {
  const col = LANG === "uk" ? 1 : 2;
  for (const line of DICT.split("\n")) {
    const p = line.split("|");
    if (p.length !== 3) continue;
    if (!p[0].includes("{}")) EXACT.set(p[0], p[col]);
    else PATTERNS.push([new RegExp("^" + p[0].split("{}").map((x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("([\\s\\S]*?)") + "$"), p[col], p[0].replaceAll("{}", "").length]);
  }
  PATTERNS.sort((a, b) => b[2] - a[2]); // сначала самые конкретные
}
function T(s) {
  if (LANG === "ru" || !/[А-Яа-яЁё]/.test(s || "")) return s;
  const key = s.trim(), pad = (t) => s.replace(key, () => t);
  if (EXACT.has(key)) return pad(EXACT.get(key));
  for (const [re, to] of PATTERNS) {
    const m = key.match(re);
    if (m) { let i = 1; return pad(to.replace(/\{\}/g, () => T(m[i++]))); }
  }
  for (const sep of ["; ", ", ", ". "]) { // составная строка от программы: переводим по частям
    const parts = key.split(sep);
    if (parts.length > 1) { const out = parts.map(T); if (out.some((x, i) => x !== parts[i])) return pad(out.join(sep)); }
  }
  return s;
}
function localize(root) {
  if (LANG === "ru") return;
  const walk = (n) => {
    if (n.nodeType === 3) { const t = T(n.nodeValue); if (t !== n.nodeValue) n.nodeValue = t; return; }
    if (n.nodeType === 1) {
      for (const a of ["placeholder", "aria-label", "title"]) if (n.hasAttribute(a)) n.setAttribute(a, T(n.getAttribute(a)));
      if (n.nodeName === "TEXTAREA" || n.nodeName === "SCRIPT") return;
    }
    n.childNodes.forEach(walk);
  };
  walk(root);
}
document.documentElement.lang = LANG;
