typedef struct { int type; int match; int self; } kw;
int move(int fn, int let);
int test(kw *in);
int spawn(int loop, int out, int own, int Self);
