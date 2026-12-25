create table maker (id integer primary key, name text not null);
create table item (id integer primary key, name text not null, price real, maker integer);
create view dear as select name, price from item where price > 5.0;
create trigger changed after update of price on item when old.price is not new.price
begin
  insert into log values (new.name, old.price, new.price);
end;
create table log (what text not null, was real, is_now real);
