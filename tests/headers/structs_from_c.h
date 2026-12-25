typedef struct surface { int w, h; } surface;
surface *surface_new(int w, int h);
int surface_open(surface **out);
int surface_area(const surface *s);
void surface_free(surface *s);
