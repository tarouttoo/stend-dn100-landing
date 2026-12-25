# Стенд DN100-100 (вертикальный) — 3D-лендинг

Статическая страница с интерактивной 3D-моделью стенда `stend_DN100-100_vertikalny_v11`
(147 деталей, 597 тел): вращение, зум, панорама, автоповорот, каркас, сброс камеры.

**Страница:** https://tarouttoo.github.io/stend-dn100-landing/

## Структура

- `index.html` — лендинг; вьювер на three.js r170 (вендоренная копия в `vendor/`,
  внешних CDN нет — работает полностью статично)
- `model/stend_dn100_v11.glb` — модель, glTF 2.0 (~4 МБ): имена деталей и 24 материала
  (цвета из STEP сохранены, защитный экран — прозрачный)
- `tools/export_glb.py` — конвертер STEP → GLB

## Откуда модель

STEP собирается в репо [`stand_model`](https://github.com/tarouttoo/stand_model)
(`stend_v11.py`, экспорт `cq.Assembly`): имена деталей и цвета лежат в STEP как
XCAF-метки / STYLED_ITEM на солидах — конвертер их подхватывает.

## Обновление модели

```bash
python tools/export_glb.py путь/к/stend_new.step -o model/stend_dn100_v11.glb
git add model/ && git commit -m "model: ..." && git push
```

Требуется python с `cadquery-ocp` (в `stand_model/.venv` он есть) и `numpy`.
Настройки тесселяции: `--deflection` (мм, линейное отклонение) и `--angular` (рад).
После пуша в `main` GitHub Pages пересобирается сам.
