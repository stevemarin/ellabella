-- the schema 132a's queries are checked against, while the program is built
create table item (
  id integer primary key,
  name text not null,
  price real not null,
  maker integer references maker (id),
  note text
);
create table maker (id integer primary key, name text not null, country varchar(2) not null default 'xx');
create index item_maker on item (maker);
