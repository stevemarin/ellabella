select * from t5 natural cross join t4 full outer join t2 on (d, t4.a) in (select a, b from t1)
select c, e, s0.* from (select c, e from t3) as s0 natural right join (select a, e from t4) as s1 where coalesce(e, c) = 'k'
select t4.* from t4 natural join (select d, b from t2) as s1 where (a, d) in (select a, b from t1)
select (t1.c, t1.c) in (select a, b from t1) from t1 natural right outer join t1 as n1
select t5.x, t4.e from t4 natural full join t5 natural left join t3 where (t3.c, t4.a) >= (e, x)
select *, (x, 2) in t4 from t2 natural full outer join t5 where null < t2.d order by 2
select *, *, 2.5 from t4 natural right outer join t5 join t3 on (2.5, 2) is not ('k', (3 - 3)) order by t4.a
select *, 'k', t1.c from t4 natural left join v1 full join t1 using (a) where coalesce(3, 3) < t1.a
select x, * from t4 right join t5 on e < t4.e natural left outer join t3 left join v1 where coalesce(x, 'k') < (t3.e - 3)
select (x || t2.a), *, * from t1 right join t2 using (a), t5 where (a, null) in (values (a, ('k' || c)), ((2 + x), d))
select v1.a from v1 full outer join t1 using (a) where (null, t1.b) = ((q + null), c)
select b, 2 from (t5 cross join t4 right outer join t2 on (t4.e, b) in (select a, b from t1)) cross join t3 using (b)
select * from t3 full join t2 on (t3.e, a) <> (select 1, 2 from t1) where (select 1, 2 from t1) in t4
select (v1.q || 1), *, v1.* from v1 natural full outer join t4 where (a, t4.e) <> (1, 1)
select v1.* from v1 full outer join t4 on (e, t4.e) is (select 1, 2 from t1) left join v1 as n2 order by t4.a
select v1.q, (b - (3 - 3)), b from t3 natural left join v1 where (a, b) in (select a, b from t1)
select 2, (2.5, c) in (select a, b from t1) from t4 inner join t1 using (a) right join t1 as n2 using (c) order by c
select a from (t4) natural join t5 where (t4.a, t4.a) is (2, coalesce(3, 3))
select a, (b, e) in t4 from t4 right outer join t1 using (a)
select t2.d, c, a from t2 natural full outer join t1 where (2, d, c) in (values (t1.c, null, d), ((d - b), b, 1))
select t5.*, * from t3 natural join t3 as n1 inner join t5 on (t5.x, x) in (select a, b from t1)
select coalesce(coalesce(x, x), 2), * from v1 natural left join t5 where (a, t5.x) in (select a, b from t1)
select *, (t2.a, t2.d) in (select a, b from t1) from t4 natural right outer join t2
select * from v1 inner join t4 using (a) natural inner join t2 where (e, 2) in (select a, b from t1) order by b
select x, a, t5.* from t1 natural cross join t5 where (x, t5.x) in (select a, b from t1)
select t5.*, q from t5 right join t2 inner join v1 using (a) where coalesce(x, x) < (v1.q - 3)
select *, v1.a, e from v1 natural full outer join t3 where (1, v1.q) in (values ((v1.q - e), 1), (2, e))
select coalesce(t4.a, x) from t4, t5 right outer join v1 on (v1.q, null) = ('k', t4.e) where 'k' is null
select t5.x from t4 natural left outer join t5 where (e, t4.e) in (select a, b from t1) order by t5.x
select 2.5 from t1 natural join (select e, b from t3) as s1 join t1 as n2 using (b) where ('k', b) >= (select 1, 2 from t1)
select (t2.b, a, q) >= (select 1, 2, a from t1), *, t2.* from v1 natural right outer join t2
select coalesce(2, (t2.d + 1)), *, v1.* from v1 left join t2 on coalesce(q, null) <> 1 natural full join t3
select *, * from (v1) left join t5 on (x, t5.x) in (select a, b from t1) natural left outer join t4 order by a
select 2.5 from t2 right join t2 as n1 using (d) where (d, d) is not (2.5, (3 || t2.d))
select 2, null, coalesce(2.5, 'k') <> t1.b from v1 natural inner join t1 where 2.5 = c
select * from v1 right join t1 using (a) where (v1.q, 2.5) between (2, c) and ((a - a), c)
select n1.d from t2 natural join t2 as n1 where (1, b) < (a, a) order by b
select (a, x) in (select a, b from t1), t5.x, * from t5 natural full join (t4) natural full outer join t2
select *, (e, e) = ((3 - 3), e) from (select a, e from t4) as s0 full outer join t2 on e <> coalesce(3, null) where e = e
select *, *, e from t1 join t4 natural left outer join t3 where (c, t1.c) in (select a, b from t1)
select (a, (a + a)) <> (select 1, 2 from t1), (n1.q - null), (n1.q, q) = (v1.q, a) from v1 natural left join v1 as n1
select 'k' from t1 inner join v1 full outer join t5 on (q, x) in (select a, b from t1)
select *, * from v1 full join t2 using (a) where (a, 2) in (values (1, 2), (a, b))
select * from v1 natural full outer join v1 as n1, t5 where (q, q) in t4
select *, t5.x from t5, t1 natural full join t4 where coalesce(t4.a, t1.a) = t4.a
select t4.*, 2.5 from t5 full join t5 as n1 using (x) right join t4 on (n1.x, t4.e) in (select a, b from t1) order by (x - e)
select *, t4.e, b from t4 full join t3 using (e) where (t4.e, t4.e) in (values (t4.e, t3.c), ((b || t3.c), t4.a))
select * from t3 natural cross join v1 where (v1.q, v1.q) < ((null + 3), (3 || v1.q))
select * from t4 full join t2 on ('k', b, t4.a) in (select a, b, c from t1)
select q, *, (2.5, v1.q) in t4 from v1 natural join t5
select *, 2.5 from (select a, e from t4) as s0 full outer join v1 using (a)
select * from t2 right outer join (t1)
select s0.*, t4.e from (select a, b from t1) as s0 natural cross join (t4 right outer join t1)
select ('k' + (t2.a - 2.5)) from t3 natural full join t2 natural right outer join t5
select t5.*, (t5.x + c) <> t1.c from t5 natural full outer join t3 natural inner join t1 order by (c - 3)
select b from (select e, b from t3) as s0 cross join t2 using (b) full join t3 using (b)
select * from (select a, c from t1) as s0 full outer join t3 right join t3 as n2
select *, s1.d from (select b, e from t3) as s0 full outer join (select b, d from t2) as s1 using (b) natural inner join t3
select *, a from (t5 full join t2 on x in (x, d)) natural cross join v1 where (select 1, 2 from t1) < (x, a)
select *, t1.a, 1 from (select b, e from t3) as s0 natural right join t1 where b <> c
select coalesce(a, t3.b) from t3 natural full join v1 where (select 1, 2 from t1) in t4 order by (v1.a || 2.5)
select t3.e from t3 full join t3 as n1 on (select 1, 2 from t1) in (select a, b from t1)
select b from (t3, v1) natural full outer join t2 where v1.a < t3.e
select t4.* from t4 natural full outer join v1, t3
select t1.*, *, t2.* from t2 natural full outer join t1 where (select 1, 2 from t1) in t4
select 1 from (t5) natural full join t2
select *, *, * from (select e, a from t4) as s0 natural full outer join (select c, a from t1) as s1 where (3 - s0.a) < s1.a
select v1.*, q from t1 full outer join v1 using (a)
select *, *, v1.q from v1 natural full outer join (t4)
select t5.x, (x + v1.q) from (t5) natural right outer join v1
select v1.a, 2, t2.* from t2 full join v1 on v1.q < v1.q
select t1.b, * from t5 natural right join v1 right outer join v1 as n2 on null = coalesce(3, 3) full join t1
select a from t4 right join (select a, b from t1) as s1 using (a)
select t1.a from t2 full join t4 left join (t1) using (b) right join t3
select *, s1.* from t2 natural right outer join (select d, a from t2) as s1
select *, a, * from t1 natural full join t2
select *, *, t3.* from v1 left outer join t3 full join v1 as n2 on null = (c - v1.a) where t3.e = coalesce(3, c)
select * from t3 natural right join v1 natural left outer join v1 as n2 where (select 1, 2 from t1) in t4
select (t3.e || n2.a), * from t3 full join v1, v1 as n2 where b = null
select (1 - n1.a) from t4 right outer join t4 as n1 order by n1.e
select ((a + t4.a) || null), c from t4 full join t3 using (e)
select v1.*, (t2.b - 2), (v1.q - v1.q) from v1 full join t2 using (a)
select coalesce(2.5, t5.x) from t5 natural full join t4 where t5.x < (null + e)
select (t1.c || t1.b), * from t2 right join t1 on c in (t2.a, t2.d)
select s0.b from (select c, b from t3) as s0 right join t4 natural left join (select e, a from t4) as s2 order by a
select *, 2.5 from t2 natural full join (select a, c from t1) as s1 left join t5
select * from t3 right outer join t1 where case ('k', (3 - t3.c)) when (coalesce(3, 1), t3.c) then 1 else 0 end
select t3.e, * from v1 right outer join t1 using (a), t3
select *, q from t4 left join v1 using (a) natural full outer join v1 as n2 order by n2.q
select (t1.b - 2.5) from t1 natural right outer join ((select e, b from t3) as s1 inner join t3 using (b))
select a, 2, * from (t5 right join t2) where (b, (3 - x), b) = ('k', (t5.x || b), (3 + d))
select t4.a, * from v1 natural full outer join t4 where (t4.e, (2 + 3)) in (values (v1.q, e), (null, (3 || 'k')))
select *, * from v1 natural left outer join t4 natural full outer join t2
select coalesce((3 + 3), n1.q), coalesce(a, coalesce(3, q)), * from v1 natural right outer join v1 as n1 where null = n1.a
select *, *, t1.a from t1 natural full join v1 where (2.5 || 3) <> coalesce(v1.a, t1.c)
select 2.5, * from (select e, b from t3) as s0 right join t2 using (b) order by 1
select n1.*, x, * from t5 natural full join t5 as n1 where t5.x <> 1
select t3.*, *, * from v1 full join t1 using (a) full outer join t3 on q < t3.b
select (b || 1), *, x from t3 right join t5 order by coalesce(b, t3.c)
select *, (a + null) from t3 left outer join t4 using (e) natural right join t5 natural join t1
select *, (t4.a - a) <> e from t4 natural right outer join t2
select *, a from v1 natural full outer join t2
select * from t2 right outer join t1 using (b)
select ((a - 3) || coalesce(3, 3)), * from v1 full join t5 on (v1.a + 3) = (t5.x + t5.x) where a < v1.a order by 1
select * from t4 full join t2
select c, v1.q, 'k' from t1 full outer join v1
select 2, * from v1 natural right outer join t5, t5 as n2
select *, * from t2 full outer join t3 using (b)
select ((3 - x) + t5.x), t5.x < 1 from t5 right join t4 on x < (3 || 3)
select (t4.a - coalesce(t4.e, t1.c)), *, * from t4 right outer join t1 using (a) order by a
select (e - e), *, n1.a < coalesce(3, 3) from t4 natural inner join t4 as n1 where e < (3 + 3)
select 'k', t5.x from t2 natural inner join t5
select *, t2.b from t2 natural join (select a, e from t4) as s1 where (coalesce(null, t2.b), d) in (select a, b from t1)
select (('k' - v1.q) || s2.e), * from v1, t1 natural left outer join (select e, a from t4) as s2 order by coalesce(1, 'k')
select *, * from t3 natural inner join (select c, e from t3) as s1
select *, x from t1 natural left join (t5) order by t1.b
select * from t2 left outer join t3 using (b) natural join t1
select a, t2.* from t2 natural left join t3
select * from t3 natural left join t4 order by t3.c
select coalesce('k', t2.b) from t5 left outer join t2 natural inner join t4 order by e
select * from t4 natural join t2
select coalesce((2 || t4.a), 1), d, 'k' from t2 natural inner join t4
select t1.a = coalesce(c, t2.a), *, 'k' from t2 full outer join t1 using (c) order by (3 - d)
select null from t2 left outer join t4 on (a, a) and 1 where (1, 2) in (values (1, 2), (a, a))
select *, *, b from t1, (select e, a from t4) as s1 left join t3 using (e, c)
select a from (t3, t1) natural left outer join t2 natural full join t4 join v1 using (b)
select t3.e, *, c from t3 cross join t3 as n1 using (b) natural full join t5
select *, (2.5 + (3 || e)) from v1 join (select b, e from t3) as s1 using (q) right join t3 using (q)
select t1.a from t1 inner join t4 using (c) where t1.b <> a
select v1.*, * from t3 left join v1 using (c) natural join t2
select * from t3 left outer join t2 using (c) natural cross join t3 as n2 natural cross join t1
select (select 1, 2 from t1) in t4, d from t5 left join t5 as n1 on ((x, (x || 3)) + 1) = 2, t2 order by (n1.x || 3)
select * from (t3) cross join (select a, b from t2) as s1 full outer join v1 using (b, e) where q is null
select c in (v1.a, (v1.a, coalesce(1, s0.a))), * from (select a, c from t1) as s0 left join v1 using (c) order by q
select t4.a, * from t3 join t4 on 2.5 = t4.e left join t3 as n2 where ((select 1, 2 from t1) + 1) = 2
select x, (coalesce(null, b) || 'k'), t3.e <> c from t5 full outer join t1 using (e), t3 natural cross join t3 as n3
select *, * from t3 natural right outer join v1 right join t2 left join t5 using (b)
select v1.*, * from v1 cross join v1 as n1 using (c) right outer join t1
select * from (t5 natural full outer join t2) natural right join t4 where ((t5.x, null) + 1) = 2
select *, 2.5, * from t5 natural right outer join (v1) full outer join t1 left outer join t2 using (a, c) where (x, a) in t4
select *, b, case (x, x) when ((b + x), 'k') then 1 else 0 end from t5 join t1 using (x)
select null, (2 + 'k') from t1 left outer join t1 as n1 using (b) where (null, b) in (select a, b, c from t1) order by n1.b
select *, ((2 || 3), (3 + t3.e)) and 1 from t2 cross join t3 order by t3.b
select * from t2 full join t5 on (1, 2) in (values (2, x), (('k' || x), t5.x)) full outer join t4 using (a) join v1 using (e)
select s2.c from t3 left outer join t1 using (c) full outer join (select e, c from t3) as s2 using (a)
select * from v1 full join (v1 as n1 left join t5 using (q)) using (q)
select *, a, * from t2 inner join t4 using (a) right outer join (v1) on v1.q <> e left outer join ((v1 as n3)) using (a)
select *, q from v1 left join v1 as n1 using (a) inner join v1 as n2 using (a)
select d from t2 full outer join t2 as n1 using (a)
select 1 from v1 left join (select b, d from t2) as s1 using (q) join t4 where null = e
select a, a from (select b, e from t3) as s0 left join v1 on (e, b) in (select a, b, c from t1) where q < coalesce(3, null)
select 1, t1.a from t1, t2 cross join (select b, c from t3) as s2 on (s2.b, null) in t4 right join t2 as n3 order by c
select coalesce(b, d) is null from t1 natural join t2 cross join t3 using (a) order by t2.a
select *, * from (t1 natural right join t4 join t1 as n2 on b = coalesce(c, 3)) full outer join t2 where c = t1.c order by a
select v1.a, *, v1.* from v1 join (select b, a from t2) as s1 join v1 as n2 using (e)
select *, *, * from t4 join t4 as n1 on coalesce((3 || e), n1.a) is null cross join t3
select coalesce(b, 2), * from t3 full join (select b, e from t3) as s1 using (a, c)
select *, n1.x, ((n2.x, x) + 1) = 2 from t5 full join t5 as n1 using (x) inner join t5 as n2 on (x, 1) >= (x, x)
select x, n1.x = n1.x from t5 inner join t5 as n1 where (n1.x + x) <> t5.x
select *, t4.a, * from t4 left join t4 as n1 using (a) where ((t4.a + 3), coalesce(e, 1)) in (select a, b from t1)
select *, *, b from t2 inner join (select e, b from t3) as s1 where t2.d is null
select x, *, x from t1 full outer join t2 using (c), t5 where (1, 2) in (values (1, 2, 3), (t1.b, d, c))
select ((3 - s0.a) || a) from (select a, e from t4) as s0 full join t2 using (e)
select (a || v1.a), * from t5 join v1 using (x) where (((v1.a + x), q) + 1) = 2 order by a
select b, 2 from t3 right outer join (select a, b from t2) as s1 using (b), t3 as n2
select t4.*, *, a from t1, t1 as n1 natural right join t4
select * from t5 left join t2 using (x)
select n2.* from (v1) join t1 using (q) right outer join v1 as n2 full outer join (select c, b from t1) as s3 using (a)
select * from v1 inner join t2 using (q) right join t5 full join t5 as n3 using (d)
select s0.a, t3.c from (select e, a from t4) as s0 cross join t3 using (b) full join t5 on c is null order by 2
select b, x, coalesce(1, a) = b from t2, t3 left join t5 using (b) where t5.x <> b
select *, a, (t5.x + coalesce(3, null)) from t5 full join t4 on (a, x) is not (x, x, (3 || t5.x))
select q, a, ((v1.a - 3) - coalesce(x, 3)) from t5 join v1 using (x) order by coalesce(a, x)
select coalesce(coalesce(3, 3), coalesce(b, null)) from v1 right outer join t1 on (3 + a) = a
select *, * from (t5 inner join t3 using (x) left join t3 as n2 on n2.b = (x - b)) right outer join t2 order by e
select a, *, 1 from t1 right join t5 using (a)
select (b, n2.b, c) = (n2.b, coalesce('k', 3), n2.a), * from t3 inner join t1 using (e), t1 as n2
select *, e from v1 right outer join ((select d, b from t2) as s1 right outer join t4 using (b)) where s1.b is null
select s0.*, * from (select e, a from t4) as s0 join t3 using (a) where (e, a) in (select a, b, c from t1)
select b, *, (d - 2) from t1, t2 full join t1 as n2 on t2.d < null where null <> coalesce(t1.c, 2.5)
select coalesce((2 - n3.c), t1.b), t1.c, * from t3 cross join (t3 as n1 full join t1 on c = c, t1 as n3)
select coalesce(1, e), * from t4 right outer join t2 left outer join (select e, a from t4) as s2 on (null, (e - 3)) in t4
