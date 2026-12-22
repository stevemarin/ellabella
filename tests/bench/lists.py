def once(k): return sum(x for x in (x * 2 + k for x in range(1000000)) if x % 3 == 0)
print(sum(once(k) for k in range(2, 0, -1)))
