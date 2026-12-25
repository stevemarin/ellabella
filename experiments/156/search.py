def find(grid, x):
    for i, row in enumerate(grid):
        for j, y in enumerate(row):
            if y == x: return [i, j]
    return []

def first_factor(n):
    d = 2
    while d * d <= n:
        if n % d == 0: return d
        d += 1
    return n

def kind(n):
    if n < 0: return "negative"
    if n == 0:
        return "zero"
    elif n > 100:
        return "large"
    size = n // 10
    for i in range(0, size):
        if i == 3: return "over 30"
    return "small"

print(find([[1, 2], [3, 4]], 3), find([[1]], 9))
print([first_factor(n) for n in [7, 15, 49, 91]])
print([kind(n) for n in [-1, 0, 500, 45, 12]])
