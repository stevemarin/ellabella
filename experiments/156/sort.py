def bubble(xs):
    a = list(xs)
    n = len(a)
    for i in range(0, n):
        swapped = False
        for j in range(0, n - 1 - i):
            if a[j] > a[j + 1]:
                a[j], a[j + 1] = a[j + 1], a[j]
                swapped = True
        if not swapped: break
    return a

def gcd(a, b):
    x = a
    y = b
    while y != 0:
        x, y = y, x % y
    return x

def odd_sum(limit):
    total = 0
    n = 0
    while True:
        n += 1
        if n % 2 == 0: continue
        if n > limit: break
        total += n
    return [total, n]

print(bubble([5, 2, 9, 1, 5, 6]), bubble([]))
print(gcd(48, 36), gcd(17, 5))
print(odd_sum(10))
