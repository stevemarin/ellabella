def primes(n):
    b = [True] * n
    count = 0
    for i in range(2, n):
        if b[i]:
            count += 1
            for j in range(i * i, n, i): b[j] = False
    return count
print(primes(500000))
