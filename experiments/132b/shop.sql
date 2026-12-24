-- the schema 132b's statements are checked against, while the program is built
create table item (id integer primary key, name text not null, price real not null, maker integer references maker (id), note text, unique (name, maker));
create table maker (id integer primary key, name text not null unique, country varchar(2) not null default 'xx');
create index item_maker on item (maker);
create unique index maker_country on maker (country, name desc);
create table pic (item text, data blob, size int not null, primary key (item, size));
create view dear (what, cost) as select name, price from item where price > 5;
create temp table seen as select id, note from item;
create trigger t1 after insert on item begin update maker set country = 'zz' where id = new.maker; delete from pic; end;
create view counts as with c as (select maker, count(*) as n from item group by maker) select m.name, c.n from maker m join c on c.maker = m.id;
