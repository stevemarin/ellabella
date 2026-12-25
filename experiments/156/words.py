text = "the cat saw the dog and the dog saw the cat"

def count_words(text):
    counts = {}
    for w in text.split(" "):
        counts[w] = counts.get(w, 0) + 1
    return counts

counts = count_words(text)
for w, n in counts.items(): print(w, n)

longest = ""
seen = {}
for w, n in counts.items():
    if n == 1: continue
    if len(w) > len(longest): longest = w
    seen[w] = n * 10
    seen[w] += 1
print(longest, seen["the"], seen["dog"])
total = 0
i = 0
while True:
    i += 1
    if i > 5: break
    total += i * i
total //= 2
print(total, i)
lo, hi = 3, 8
print(hi - lo)
