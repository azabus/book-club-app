-- Проверка ADR-002: модель данных «книга / рецензия / публикация в клуб». Изоляция личного трекера и отсутствие дублей.
DROP SCHEMA IF EXISTS adr2 CASCADE; CREATE SCHEMA adr2; SET search_path=adr2;
CREATE TABLE users(id int PRIMARY KEY); CREATE TABLE clubs(id int PRIMARY KEY);
CREATE TABLE memberships(club_id int, user_id int, PRIMARY KEY(club_id,user_id));
CREATE TABLE books(id int PRIMARY KEY, title text);
CREATE TABLE reviews(id serial PRIMARY KEY, author_id int NOT NULL, book_id int NOT NULL, body text, UNIQUE(author_id, book_id));  -- личный трекер: рецензия принадлежит автору
CREATE TABLE review_publications(review_id int REFERENCES reviews(id), club_id int REFERENCES clubs(id), PRIMARY KEY(review_id, club_id));  -- в клуб попадает только через явную публикацию
INSERT INTO users SELECT generate_series(1,6); INSERT INTO clubs VALUES (1),(2);
INSERT INTO memberships VALUES (1,1),(1,2),(1,3),(2,3),(2,4),(2,5);          -- участник 3 состоит в обоих клубах; 6 — ни в одном
INSERT INTO books VALUES (10,'Книга A'),(11,'Книга B');
INSERT INTO reviews(author_id,book_id,body) VALUES (3,10,'рецензия 3/A'),(3,11,'личная заметка 3/B (не публиковалась)'),(1,10,'рецензия 1/A');
INSERT INTO review_publications VALUES (1,1),(1,2),(3,1);                     -- рецензия 3/A опубликована в ДВА клуба без копий
\echo '--- 1. Одна рецензия в двух клубах: строк в reviews / связей:'
SELECT (SELECT count(*) FROM reviews WHERE author_id=3 AND book_id=10) AS rows_in_reviews, (SELECT count(*) FROM review_publications WHERE review_id=1) AS clubs_linked;
\echo '--- 2. Личный трекер участника 3 (видит все свои, включая непубликованную): ожидаем 2'
SELECT count(*) AS my_tracker FROM reviews WHERE author_id=3;
\echo '--- 3. Лента клуба 2 глазами участника 4: ожидаем 1 (только опубликованная 3/A)'
SELECT count(*) AS club2_feed_for_user4 FROM review_publications p JOIN reviews r ON r.id=p.review_id WHERE p.club_id=2 AND EXISTS(SELECT 1 FROM memberships m WHERE m.club_id=p.club_id AND m.user_id=4);
\echo '--- 4. Лента клуба 1 глазами участника 4 (не член клуба 1): ожидаем 0'
SELECT count(*) AS club1_feed_for_nonmember4 FROM review_publications p JOIN reviews r ON r.id=p.review_id WHERE p.club_id=1 AND EXISTS(SELECT 1 FROM memberships m WHERE m.club_id=p.club_id AND m.user_id=4);
\echo '--- 5. Утечка личной заметки (3/B) в любую клубную ленту: ожидаем 0'
SELECT count(*) AS leaked FROM review_publications WHERE review_id=2;
\echo '--- 6. Попытка дубля рецензии автора на ту же книгу: ожидаем ошибку уникальности'
DO $$ BEGIN INSERT INTO reviews(author_id,book_id,body) VALUES (3,10,'дубль'); RAISE NOTICE 'ДУБЛЬ ВСТАВЛЕН (плохо)'; EXCEPTION WHEN unique_violation THEN RAISE NOTICE 'дубль отклонён уникальным ключом (ожидаемо)'; END $$;
DROP SCHEMA adr2 CASCADE;
