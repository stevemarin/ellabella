with t as (select 1) select * from t
with t as (select 1 as a, 'x' as b), u(c) as (select a + 1 from t) select c, b from u join t on u.c > t.a
with recursive n(i) as (select 1 union all select i + 1 from n where i < ?) select sum(i) from n
with recursive n(i, s) as (select 1, 'a' union all select i + 1, i from n where i < 9) select i, s from n
with n(i) as (values (1), (2), (3)) select i from n
values (1, 'a'), (2, null)
values (1, 'a'), (2)
with t(a, b) as (select 1) select * from t
with t as (select * from t) select * from t
with t as (select 1), t as (select 2) select * from t
with item as (select 1 as z) select z from item
with item as (select 1 as z) select name from item
with t as (select 1) insert into maker (name) select 'x' from t
with t as (select 1) delete from t
with t as (select id from item) delete from maker where id in t
with t as (select id from item) delete from maker where id in (select id from t)
with t as (select id from item) select (select count(*) from t), (with u as (select id from t) select max(id) from u)
select * from (with a as (select id from item) select id from a) where id > 1
with t as materialized (select 1 as q) select q from t
select name, row_number() over (order by price) from item
select name, rank() over (partition by maker order by price desc) as r, sum(price) over w as running from item window w as (partition by maker order by id rows between unbounded preceding and current row)
select name, sum(price) over w from item
select name, sum(price) over w from item window v as (order by id)
select lag(name) over (order by id), lead(price, 1, 0.0) over (order by id), first_value(name) over (order by id) from item
select row_number() from item
select upper(name) over () from item
select name from item where row_number() over () = 1
select name from item order by row_number() over (order by price)
select name from item group by rank() over ()
select sum(price) filter (where maker = 1), count(*) filter (where note is null) over () from item
select upper(name) filter (where 1) from item
select rank() filter (where 1) over () from item
select count(distinct name) over () from item
select avg(price) over (order by id rows between 2 preceding and 2 following) from item
select avg(price) over (order by id rows between 2 following and 2 preceding) from item
select avg(price) over (order by id rows between current row and unbounded preceding) from item
select avg(price) over (order by id rows unbounded following) from item
select avg(price) over (order by id groups 1 preceding exclude ties) from item
select avg(price) over (order by nope) from item
select avg(price) over (w rows 1 preceding) from item window w as (order by id)
select sum(count(*)) over (order by maker) from item group by maker
insert into maker (id, name) values (1, 'a') on conflict (id) do update set name = excluded.name
insert into maker (id, name) values (1, 'a') on conflict (name) do nothing
insert into maker (id, name) values (1, 'a') on conflict (country) do nothing
insert into maker (id, name) values (1, 'a') on conflict (name, country) do update set country = maker.country || excluded.country where maker.id > 3 returning id
insert into maker (id, name) values (1, 'a') on conflict do nothing
insert into maker (id, name) values (1, 'a') on conflict (id) do update set nme = 1
insert into maker (id, name) values (1, 'a') on conflict (id) do update set name = excluded.nme
insert into item (name, price) select name, 1 from maker on conflict do nothing
insert into item (name, price) select name, 1 from maker where true on conflict (name, maker) do update set price = price + excluded.price
insert into item (name, price) values ('a', 1) on conflict (name) do nothing
insert into pic (item, size) values ('a', 1) on conflict (size, item) do nothing on conflict do nothing
insert into maker as m (id, name) values (1, 'a') on conflict (id) do update set name = m.name || 'x'
insert or ignore into maker (name) values (?)
replace into maker (id, name) values (?, ?)
insert into maker default values
insert into dear values ('a', 1)
delete from dear
update counts set n = 1
select what, cost from dear
select name, n from counts order by n
select * from dear join counts on what = name
select nme from dear
create view cheap as select name from item where price < 2
create view cheap (a, b) as select name from item
create view cheap as select nme from item
create view dear as select 1
create view p as select ?
create temp view if not exists q as select 1 as a
pragma user_version
pragma user_version = 3
pragma table_info(item)
pragma journal_mode = wal
pragma foreign_keys = on
pragma foreign_keys
pragma foreign_key_list(item)
pragma foreign_key_check
pragma index_list(item)
pragma index_info(item_maker)
pragma integrity_check
pragma quick_check
pragma busy_timeout = 100
pragma busy_timeout
pragma cache_size = -2000
pragma cache_size
pragma synchronous
pragma synchronous = off
pragma page_size
pragma page_size = 4096
pragma page_count
pragma freelist_count
pragma data_version
pragma temp_store
pragma temp_store = 2
pragma mmap_size
pragma mmap_size = 0
pragma encoding
pragma encoding = 'UTF-8'
pragma application_id
pragma application_id = 7
pragma wal_checkpoint
pragma optimize
pragma usr_version
pragma user_version = ?
select data, x'00ff', substr(data, 1, 2) from pic
select x'0f1' from pic
select note is distinct from name, note is not distinct from name from item
select name from item where maker in (with a as (select 1) select * from a)
select name from item where (values (1))
select name from item where exists (values (1))
update or ignore maker set name = 'a' where id = 1
select max(id, 3), min(name) from item
