struct fixed { const int id; const char *const name; };
int use_fixed(const struct fixed *x);
struct fixed *make_fixed(void);
