def escapes(cr, ci):
    zr = zi = 0.0
    for _ in range(100):
        if zr * zr + zi * zi > 4.0: return 1
        zr, zi = zr * zr - zi * zi + cr, 2.0 * zr * zi + ci
    return 0
print(sum(escapes(x / 200.0 - 1.5, y / 200.0 - 1.0) for y in range(400) for x in range(400)))
