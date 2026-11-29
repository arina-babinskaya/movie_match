# Emerald Aurora

Темно-бирюзовый холст, мягкий изумрудный градиент и две тонкие световые дуги задают базовое оформление. Центральный заголовок и поле поиска сохраняют визуальный приоритет. На первом экране также доступны фильтры. Inter Variable используется для навигации и текста. Английские строки и форматирование `en-US` собраны в `locale.ts`. Данные каталога отображаются в исходном виде.

| Токен | Значение | Назначение |
|---|---|---|
| `background` | #062B30 | Тёмный океан |
| `ambient-deep` | #07383D | Бирюзовая глубина |
| `glow` | #22D4A5 | Изумрудное свечение |
| `accent`, `action` | #4EF0C4 | Мятные активные элементы и основные действия |
| `aurora-blue` | #7CCDF0 | Голубой свет |
| `accent-light` | #C4F5FF | Светлые детали и заголовок |
| `paper` | #F8FCFC | Основной текст |
| `surface` / `elevated` | #0C353C / #12424A | Карточки и popover |
| `muted` | #AAC9CA | Подписи и метаданные |
| `focus` | #A3FFF0 | Контур фокуса |

## Жанровые варианты

Тема охватывает Search или Movie Details и верхнюю навигацию через `data-theme` на оболочке приложения. Favorites и History используют Emerald Aurora. При возврате в Search восстанавливаются выдача, фильтры и тема. Пока идёт запрос, сохраняется прежняя палитра. При ошибке, пустой выдаче или отсутствии поддерживаемого жанрового сигнала используется Default.

Акцентные шрифты хранятся локально и заданы в `themes/fonts.css`. Cormorant Garamond используется в Horror, Fantasy, Romance, Noir, Historical и Western. Nunito выделяет Animation, Family и Comedy. Space Grotesk используется в Sci-Fi, Documentary и Music. Barlow Condensed используется в Action, Sport, War и Adventure. Основной текст, фильтры и кнопки используют Inter.

Horror сочетает бордовый туман, строгие рамки и прописные заголовки. Animation использует кольца, звёзды и пастельную навигацию. Family оформлен кремово-золотым светом с мотивом солнца. Sci-Fi использует звёзды, орбиты и геометрические рамки. Fantasy использует лесные и золотые акценты. Romance — мягкий свет и курсив. Action и Sport используют диагонали. Noir использует графит и дождь. Анимации декора отключаются при `prefers-reduced-motion`.

Полная карточка использует hero на всю ширину страницы. Изображение плавно переходит в фон темы, а постер и заголовок расположены у нижнего края. Секции Overview, Cast, Crew, Details и Production разделены тонкими линиями. Cast сохраняет порядок имён и показывает шесть записей до раскрытия полного списка. Избранное меняется с обоих уровней карточек. Фильтры закрываются по Escape с восстановлением фокуса или при клике снаружи. При недоступности изображения применяется заглушка.

[Правила выбора и добавления тем](themes.md)

## Скриншоты

- [Emerald Aurora, главная](screenshots/home-desktop.png)
- [Точное совпадение и 26 результатов](screenshots/results-desktop.png)
- [Horror](screenshots/horror-desktop.png)
- [Animation](screenshots/animation-desktop.png)
- [Family](screenshots/family-desktop.png)
- [Horror Movie Details](screenshots/details-horror.png)
- [Animation Movie Details](screenshots/details-animation.png)
- [Action Movie Details](screenshots/details-action.png)
- [Sci-Fi Movie Details](screenshots/details-sci-fi.png)
- [Cast и метаданные](screenshots/details-cast-metadata.png)
- [Movie Details на мобильном](screenshots/details-mobile.png)
- [Sci-Fi](screenshots/sci-fi-desktop.png)
- [Фильтры](screenshots/filters-desktop.png)
- [Избранное](screenshots/favorites-desktop.png)
- [История](screenshots/history-desktop.png)
- [Мобильная главная](screenshots/home-mobile.png)
