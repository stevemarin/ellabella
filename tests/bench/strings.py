text = "\n".join(str(i * 7) for i in range(200000))
print(sum(int(s) for s in text.split("\n")))
