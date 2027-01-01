// has: /// The result is never null.
// has: /// Already documented.
__attribute__((returns_nonnull)) int *pick(int *q);
int *_Nonnull marked(int *q);
/// Already documented.
__attribute__((returns_nonnull)) int *documented(int *q);
int *plain(int *q);
