namespace Demo.Sql;

public class DerivedFirst
{
    public async Task Update()
    {
        await _db.ExecuteAsync("UPDATE a SET x = 1 FROM (SELECT * FROM Z) q JOIN A a ON a.x = q.x");
    }

    public async Task Delete()
    {
        await _db.ExecuteAsync("DELETE b FROM (SELECT * FROM Z) q JOIN B b ON b.x = q.x");
    }
}
