m = {}
for i in range(1000000):
    k = i * 7919 % 1000
    m[k] = m.get(k, 0) + 1
print(len(m), m[7])
