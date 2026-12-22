w = list(range(1000000))
def total(w):
    acc = 0
    for i in range(len(w)): acc += w[i]
    return acc
print(sum(total(w) for _ in range(50)))
