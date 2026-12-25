struct node { struct node *next; int v; };
struct node *f(struct node *n);
struct a;
struct b { struct a *a; };
struct a { struct b b; int k; };
int g(struct a *x, struct b *y);
