namespace Demo.Sql;

public class ReadAndWrite
{
    public async Task Bump()
    {
        await _db.ExecuteAsync("UPDATE dbo.Contador SET Valor = (SELECT MAX(Valor) FROM dbo.Contador) WHERE Id = 1");
    }
}
