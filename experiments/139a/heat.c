/* 139a-array-stencil.msp's heat, as a C programmer writes it: nothing is
   checked, and restrict says that the grids don't overlap. */
void heat_hand(int64_t n, int64_t m, const double *restrict u, double rate, double *restrict v) {
  for (int64_t i = 1; i < n - 1; i++)
    for (int64_t j = 1; j < m - 1; j++)
      v[i * m + j] = u[i * m + j] + rate * ((((u[(i - 1) * m + j] + u[(i + 1) * m + j]) + u[i * m + j - 1]) + u[i * m + j + 1]) - 4.0 * u[i * m + j]);
}
