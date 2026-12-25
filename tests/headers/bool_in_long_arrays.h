typedef struct { _Bool ok; int v; } row;
typedef struct { row rows[10]; } table;
int rows(const table *t);
